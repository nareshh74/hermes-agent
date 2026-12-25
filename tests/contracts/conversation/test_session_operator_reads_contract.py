"""The rollout, resume and restart reads agree across storage backends."""

from persistence import SessionId
from persistence.conversation.messages import NewMessage
from persistence.conversation.sessions import NewSession, SessionLineageKind


def test_rollout_and_restart_distinguish_messages_from_activity(backend, scope_a):
    store = backend.open(scope_a)
    root, child, background = map(SessionId, ("root", "child", "background"))
    store.sessions.create(NewSession(root, "cli"))
    store.sessions.create(NewSession(
        child, "cli", cwd="child-workspace", parent_session_id=root, lineage_kind=SessionLineageKind.BRANCH,
    ))
    store.sessions.create(NewSession(background, "cron"))
    message_at = 1_800_000_000.0
    store.messages.append(child, NewMessage(role="user", content="hello", timestamp=message_at))
    store.messages.append(background, NewMessage(role="user", content="cron", timestamp=message_at + 60))
    store.sessions.touch_activity(child, message_at + 10, description="tool running")
    store.sessions.touch_activity(background, message_at + 60, description="cron running")

    assert store.sessions.newest_message_at(("cron",)) == message_at
    [lease] = store.sessions.rollout_activity([child, background], ("cron",))
    assert (lease.session_id, lease.description, lease.timestamp) == (child, "tool running", message_at + 10)
    family = store.sessions.restart_family_activity(root)
    assert set(family.session_ids) == {root, child}
    assert (family.last_message_at, family.last_activity_at) == (message_at, message_at + 10)
    assert (family.activity, family.cwd) == ("tool running", "child-workspace")


def test_resume_candidates_keep_root_and_original_user_content(backend, scope_a):
    store = backend.open(scope_a)
    root, child, background, empty = map(SessionId, ("root", "child", "background", "empty"))
    store.sessions.create(NewSession(root, "cli"))
    store.sessions.create(NewSession(child, "cli", parent_session_id=root, lineage_kind=SessionLineageKind.BRANCH))
    store.sessions.create(NewSession(background, "kanban"))
    store.sessions.create(NewSession(empty, "cli"))
    parts = [{"type": "text", "text": "first turn"}]
    store.messages.append(root, NewMessage(role="assistant", content="intro"))
    store.messages.append(root, NewMessage(role="user", content=parts))
    store.messages.append(root, NewMessage(role="user", content="later"))
    store.messages.append(child, NewMessage(role="user", content="child"))
    store.messages.append(background, NewMessage(role="user", content="background"))

    [candidate] = store.sessions.resume_candidates(("kanban",), 10)
    assert (candidate.session_id, candidate.first_user_content) == (root, parts)
