import json
import sys
import time
from datetime import datetime
from types import SimpleNamespace

from .logging import log_error, log_event
from .read_tools import READ_TOOLS, READ_TOOL_FUNCTIONS


FEASIBILITY_TOOL = {
    "type": "function",
    "function": {
        "name": "report_trigger_feasibility",
        "description": (
            "Finish assessing the triggered task after any necessary read-only checks. "
            "Report infeasible if the signal cannot be completed without guessing. "
            "This function only reports a decision and does not create an appointment."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "feasible": {"type": "boolean"},
                "report": {"type": "string"},
                "date": {"type": "string"},
                "start_time": {"type": "string"},
                "end_time": {"type": "string"},
                "title": {"type": "string"},
                "location": {"type": "string"},
                "details": {"type": "string"},
                "signal_index": {"type": "integer"},
            },
            "required": [
                "feasible",
                "report",
                "date",
                "start_time",
                "end_time",
                "title",
                "location",
                "details",
                "signal_index",
            ],
            "additionalProperties": False,
        },
    },
}


def _validate_appointment(decision: dict) -> dict:
    appointment = {
        key: decision.get(key)
        for key in ("date", "start_time", "end_time", "title", "location", "details")
    }

    try:
        parsed_date = datetime.strptime(appointment["date"], "%Y-%m-%d")
        start = datetime.strptime(appointment["start_time"], "%H:%M")
        end = datetime.strptime(appointment["end_time"], "%H:%M")
    except (TypeError, ValueError) as error:
        raise ValueError("The signal does not provide a valid date and time.") from error

    if (
        parsed_date.strftime("%Y-%m-%d") != appointment["date"]
        or start.strftime("%H:%M") != appointment["start_time"]
        or end.strftime("%H:%M") != appointment["end_time"]
        or end <= start
        or not isinstance(appointment["title"], str)
        or not appointment["title"].strip()
        or not isinstance(appointment["location"], str)
        or not isinstance(appointment["details"], str)
    ):
        raise ValueError("The signal does not provide valid appointment details.")

    return appointment


def run_trigger(context, client, settings, execute_tool_calls) -> int:
    messages = [
        {
            "role": "system",
            "content": (
                "Assess the context signals as tasks. This agent can currently read calendar, weather and train connection data and perform"
                "appointment-creation tasks only. Use read-only tools to verify relevant "
                "facts. Do not write during assessment, invent missing details, or claim "
                "feasibility without evidence. Names of German cities must always be written in German as well as their umlauts must be converted to their respective letter combinations (ü -> ue, ö -> oe, ä -> ae). Select at most one signal; do not combine "
                "separate signals. Return its zero-based index as signal_index, or -1 "
                "when no signal supports an action. When finished, call "
                "report_trigger_feasibility exactly once. If no complete feasible "
                "appointment is supported, report feasible=false and explain why."
            ),
        },
        {
            "role": "user",
            "content": (
                "Determine whether a context signal can be completed now. "
                "Context data:\n"
                f"{json.dumps(context.to_dict(), ensure_ascii=False)}"
            ),
        },
    ]

    step_count = 0
    while True:
        request_args = {
            "message_count": len(messages),
            "has_tools": True,
            "phase": "trigger_feasibility",
        }
        log_event(
            "tool_call",
            settings.model,
            time.perf_counter(),
            "chat.completions.create",
            request_args,
            settings.condition.value,
        )
        try:
            response = client.chat.completions.create(
                model=settings.model,
                messages=messages,
                tools=READ_TOOLS + [FEASIBILITY_TOOL],
                tool_choice="auto",
                parallel_tool_calls=False,
            )
        except Exception as error:
            log_error(
                time.perf_counter(),
                settings.model,
                "chat.completions.create",
                request_args,
                error,
                settings.condition.value,
            )
            raise
        log_event(
            "tool_result",
            settings.model,
            time.perf_counter(),
            "chat.completions.create",
            request_args,
            settings.condition.value,
        )

        message = response.choices[0].message
        messages.append(message)
        if not message.tool_calls:
            report = message.content or "No action taken: feasibility was not established."
            print(report, file=sys.stderr)
            log_event(
                "final",
                settings.model,
                time.perf_counter(),
                "agent",
                {"response_length": len(report), "feasible": False},
                settings.condition.value,
            )
            return 0

        if len(message.tool_calls) != 1:
            raise RuntimeError("The trigger assessment must return exactly one tool call.")

        decision = None
        for tool_call in message.tool_calls:
            name = tool_call.function.name
            if name == "report_trigger_feasibility":
                if decision is not None:
                    raise RuntimeError("The model returned multiple feasibility decisions.")
                decision = json.loads(tool_call.function.arguments)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "name": name,
                        "content": json.dumps(decision, ensure_ascii=False),
                    }
                )
            elif name in READ_TOOL_FUNCTIONS:
                step_count = execute_tool_calls(
                    [tool_call],
                    messages,
                    step_count,
                )
            else:
                raise RuntimeError(f"Unsupported tool during assessment: {name}")

        if decision is None:
            continue
        if (
            not isinstance(decision, dict)
            or not isinstance(decision.get("feasible"), bool)
            or not isinstance(decision.get("report"), str)
            or not decision["report"].strip()
        ):
            raise RuntimeError("The trigger feasibility decision is malformed.")
        if not decision["feasible"]:
            print(decision["report"], file=sys.stderr)
            log_event(
                "final",
                settings.model,
                time.perf_counter(),
                "agent",
                {"response_length": len(decision["report"]), "feasible": False},
                settings.condition.value,
            )
            return 0

        signal_index = decision.get("signal_index")
        if (
            not isinstance(signal_index, int)
            or isinstance(signal_index, bool)
            or not 0 <= signal_index < len(context.signals)
        ):
            report = "No action taken: the selected context signal was invalid."
            print(report, file=sys.stderr)
            log_event(
                "final",
                settings.model,
                time.perf_counter(),
                "agent",
                {"response_length": len(report), "feasible": False},
                settings.condition.value,
            )
            return 0

        try:
            appointment = _validate_appointment(decision)
        except ValueError as error:
            report = f"No action taken: {error}"
            print(report, file=sys.stderr)
            log_event(
                "final",
                settings.model,
                time.perf_counter(),
                "agent",
                {"response_length": len(report), "feasible": False},
                settings.condition.value,
            )
            return 0

        log_event(
            "trigger_selected",
            settings.model,
            time.perf_counter(),
            "agent",
            {
                "signal_index": signal_index,
                "signal": context.signals[signal_index],
            },
            settings.condition.value,
        )
        print(f"Plan: {decision['report']}", file=sys.stderr)
        create_call = SimpleNamespace(
            id="triggered-appointment",
            function=SimpleNamespace(
                name="create_appointment",
                arguments=json.dumps(appointment, ensure_ascii=False),
            ),
        )
        execute_tool_calls([create_call], messages, step_count)
        result = messages[-1]["content"]
        print(result)
        log_event(
            "final",
            settings.model,
            time.perf_counter(),
            "agent",
            {"response_length": len(result), "feasible": True},
            settings.condition.value,
        )
        return 0
