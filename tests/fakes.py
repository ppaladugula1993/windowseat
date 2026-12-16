"""Fake streaming replies, so tests never reach a real platform."""

from types import SimpleNamespace as NS

import litellm

REAL = litellm.completion


def mock_text(text="ok"):
    """Real LiteLLM streaming path with a canned reply: real usage and cost numbers."""
    def fake(**kw):
        kw.pop("timeout", None)
        return REAL(mock_response=text, **kw)
    return fake


def tool_reply(seen=None, vision_answer="red"):
    """First call returns a ping tool call; an image call returns `vision_answer`."""
    def fake(**kw):
        if seen is not None:
            seen.append(kw)
        content = kw["messages"][0]["content"]
        if isinstance(content, list):
            return REAL(mock_response=vision_answer, model=kw["model"], messages=kw["messages"],
                        stream=True, api_key="x")
        call = NS(id="c1", type="function", index=0, function=NS(name="ping", arguments='{"word":"ok"}'))
        return iter([NS(choices=[NS(delta=NS(content=None, tool_calls=[call]))], usage=None)])
    return fake


def fake_builder(chunks, messages=None, **_):
    for c in chunks:
        calls = c.choices[0].delta.tool_calls if c.choices else None
        if calls:
            msg = NS(content=None, tool_calls=calls)
            return NS(choices=[NS(message=msg)], usage=NS(prompt_tokens=50, completion_tokens=5))
    return REAL_BUILDER(chunks, messages=messages)


REAL_BUILDER = litellm.stream_chunk_builder


def raises(exc):
    def fake(**kw):
        raise exc
    return fake
