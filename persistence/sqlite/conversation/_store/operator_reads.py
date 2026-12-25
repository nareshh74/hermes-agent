"""Read-only queries used by update rollout, resume, and restart tooling."""

import json
from collections.abc import Sequence

from persistence import SessionId
from persistence.conversation.sessions import ResumeCandidate, RestartFamilyActivity, RolloutActivity

from ..._holder import StoreHolder
from .messages import _decode_content


def newest_message_at(holder: StoreHolder, excluded_sources: Sequence[str]) -> float | None:
    marks = ",".join("?" * len(excluded_sources))
    row = holder._read_one(
        "SELECT MAX(m.timestamp) FROM messages m JOIN sessions s ON s.id = m.session_id "
        f"WHERE s.source NOT IN ({marks})",
        tuple(excluded_sources),
    )
    return row[0] if row else None


def rollout_activity(
    holder: StoreHolder, session_ids: Sequence[SessionId], excluded_sources: Sequence[str],
) -> tuple[RolloutActivity, ...]:
    if not session_ids:
        return ()
    ids = ",".join("?" * len(session_ids))
    sources = ",".join("?" * len(excluded_sources))
    rows = holder._read_all(
        "SELECT id, last_activity_description, last_activity_at FROM sessions "
        f"WHERE id IN ({ids}) AND source NOT IN ({sources})",
        (*session_ids, *excluded_sources),
    )
    return tuple(RolloutActivity(SessionId(row[0]), row[1], row[2]) for row in rows)


def resume_candidates(
    holder: StoreHolder, excluded_sources: Sequence[str], limit: int,
) -> tuple[ResumeCandidate, ...]:
    if limit <= 0:
        return ()
    marks = ",".join("?" * len(excluded_sources))
    rows = holder._read_all(
        "SELECT s.id, s.title, s.source, s.cwd, s.git_branch, s.git_repo_root, "
        "COALESCE(s.last_activity_at, s.ended_at, s.started_at) AS last_active, "
        "(SELECT m.content FROM messages m WHERE m.session_id = s.id "
        " AND m.role = 'user' ORDER BY m.id LIMIT 1) AS preview "
        f"FROM sessions s WHERE COALESCE(s.source, '') NOT IN ({marks}) "
        "AND COALESCE(s.archived, 0) = 0 AND s.parent_session_id IS NULL "
        "AND (s.message_count > 0 OR s.title IS NOT NULL) "
        "ORDER BY last_active DESC LIMIT ?",
        (*excluded_sources, limit),
    )
    return tuple(
        ResumeCandidate(SessionId(row[0]), row[1], row[2], row[3], row[4], row[5], row[6],
                        _decode_content(row[7]))
        for row in rows
    )


# A live lease keeps its original id even after messages move to a descendant.
_FAMILY_SQL = """
WITH RECURSIVE fam(id) AS (
  SELECT ? UNION SELECT s.id FROM sessions s JOIN fam ON s.parent_session_id = fam.id
)
SELECT
  (SELECT MAX(timestamp) FROM messages WHERE session_id IN fam),
  (SELECT MAX(last_activity_at) FROM sessions WHERE id IN fam),
  (SELECT group_concat(last_activity_description, ' | ') FROM sessions
     WHERE id IN fam AND ended_at IS NULL AND COALESCE(last_activity_description, '') != ''),
  (SELECT cwd FROM sessions WHERE id IN fam AND cwd IS NOT NULL ORDER BY started_at DESC LIMIT 1),
  (SELECT json_group_array(id) FROM fam)
"""


def restart_family_activity(holder: StoreHolder, session_id: SessionId) -> RestartFamilyActivity:
    with holder._read_ctx() as conn:
        row = conn.execute(_FAMILY_SQL, (session_id,)).fetchone()
    return RestartFamilyActivity(row[0], row[1], row[2], row[3], tuple(map(SessionId, json.loads(row[4]))))
