"""Every prompt is put together here, so the shared part always comes first."""

from toto.models.client import Message

INTRO = "You are part of TOTO, a team of small coding models that work on one repo together."


def build_messages(repo_context: str, job: str) -> list[Message]:
    """Put the shared repo context first and the part that is different for each job last.

    A model server keeps its work on the start of the last prompt and reuses it when the next one
    starts the same way. One different character at the start would throw that away.
    """
    return [
        {"role": "system", "content": f"{INTRO}\n\n{repo_context}"},
        {"role": "user", "content": job},
    ]
