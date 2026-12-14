"""Exercise actual HA storage, service response and pipeline event models."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.assist_pipeline.pipeline import (
    KEY_ASSIST_PIPELINE,
    PipelineEvent,
    PipelineEventType,
    PipelineRunDebug,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.intent import IntentResponse, IntentResponseErrorCode

from custom_components.continuous_conversation.const import DOMAIN
from custom_components.continuous_conversation.history import History, summarize


def run_with(code=None):
    run = PipelineRunDebug()
    response = IntentResponse(language="vi")
    if code:
        response.async_set_error(code, "Không hiểu")
    else:
        response.async_set_speech("Đã bật")
    run.events.extend(
        [
            PipelineEvent(
                PipelineEventType.STT_END, {"stt_output": {"text": "chế độ chế độ thử"}}
            ),
            PipelineEvent(
                PipelineEventType.INTENT_START, {"intent_input": "chế độ thử"}
            ),
            PipelineEvent(
                PipelineEventType.INTENT_END,
                {"intent_output": {"response": response.as_dict()}},
            ),
        ]
    )
    return run


def test_summarize():
    run = run_with()
    row = summarize("vi", run)
    assert row["stt"] == "chế độ chế độ thử"
    assert row["intent"] == "chế độ thử"
    assert row["reply"] == "Đã bật" and not row["error"]
    run.events.clear()
    assert not summarize("vi", run)
    run.events.append(
        PipelineEvent(PipelineEventType.ERROR, {"code": "stt-no-text-recognized"})
    )
    assert summarize("vi", run)["error"] == "stt-no-text-recognized"


async def test_history(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *args: fn(*args))
    runs = {"a": {"before": run_with()}, "b": {}, "c": {}}
    hass.data[KEY_ASSIST_PIPELINE] = SimpleNamespace(
        pipeline_debug=runs,
        pipeline_store=SimpleNamespace(
            data={
                k: SimpleNamespace(name=k, id=k, language="en" if k == "c" else "vi")
                for k in runs
            }
        ),
    )
    history = History(hass, "test")
    await history.start()

    async def read(**data):
        return (
            await hass.services.async_call(
                DOMAIN, "get_history", data, blocking=True, return_response=True
            )
        )["history"]

    try:
        assert not await read()
        runs["a"]["miss"] = run_with(IntentResponseErrorCode.NO_INTENT_MATCH)
        runs["b"]["device"] = run_with(IntentResponseErrorCode.NO_VALID_TARGETS)
        runs["c"]["english"] = run_with()
        runs["b"]["ok"] = run_with()
        assert len(await read()) == 3
        assert len(await read(limit=1)) == 1
        errors = await read(errors_only=True)
        assert [r["error"] for r in errors] == ["no_valid_targets", "no_intent_match"]
        assert errors[0]["reply"] == "Không hiểu"
        hass.auth = SimpleNamespace(
            async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=False))
        )
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN,
                "get_history",
                {},
                blocking=True,
                return_response=True,
                context=Context(user_id="guest"),
            )
    finally:
        await history.stop()
    assert not hass.services.has_service(DOMAIN, "get_history")
    history = History(hass, "test")
    await history.start()
    try:
        assert len(await read()) == 3
        runs["a"].update({str(i): run_with() for i in range(201)})
        assert len(await read(limit=200)) == 200
        await hass.services.async_call(DOMAIN, "clear_history", {}, blocking=True)
        assert not await read()
        assert not await history.store.async_load()
    finally:
        await history.stop()
