import json
import os
from dataclasses import dataclass
from datetime import datetime, time

import requests


@dataclass
class Context:
    now: str
    quiet_hours: list[str]
    home: str
    signals: list

    def to_dict(self) -> dict:
        return {
            "now": self.now,
            "quiet_hours": self.quiet_hours,
            "home": self.home,
            "signals": self.signals,
        }


def set_context(data_base_url: str) -> Context:
    context_data = read_context(data_base_url)
    context_json = json.loads(context_data)
    if os.getenv("NOW"):
        now = os.getenv("NOW")
    else:
        now = context_json.get("now")

    quiet_hours = context_json.get("quiet_hours", ["00:00", "08:00"])
    home = context_json.get("home", "")
    signals = context_json.get("signals", [])

    return Context(now, quiet_hours, home, signals)


def are_quiet_hours(current_time: str, quiet_hours: list[str]) -> bool:
    current = datetime.fromisoformat(
        current_time.replace("Z", "+00:00")
    ).time().replace(tzinfo=None)
    start, end = (time.fromisoformat(value) for value in quiet_hours)

    if start < end:
        return start <= current < end
    if start > end:  # Quiet hours cross midnight
        return current >= start or current < end
    raise RuntimeError("Quiet-hour start and end must differ.")


def read_context(data_base_url: str) -> str:
    """
    Reads the context from the context endpoint and returns it as a string
    :param data_base_url: Base URL of the data endpoint to retrieve information from. Is given to the agent during tool call.
    :return: Context string formatted as JSON
    """
    url = data_base_url + "/context.json"
    response = requests.get(url, timeout=15)
    response.raise_for_status()

    try:
        data = response.json()
    except ValueError as error:
        raise RuntimeError("The context endpoint was unavailable or returned a non-JSON response") from error

    return json.dumps(data, ensure_ascii=False)
