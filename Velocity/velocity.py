#!/usr/bin/python3
"""Read and set systemwide Velocity feature flags."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import tempfile


FLAGS_PATH = Path("/etc/VelocityFlags.json")
CONF_PATH = Path("/home/VelocityConf.json")


def _read_object(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _write_atomic(path, content):
    output = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False)
    temporary_path = Path(output.name)
    try:
        with output:
            output.write(content)
            temporary_path.chmod(0o644)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _definitions():
    flags = _read_object(FLAGS_PATH).get("flags", [])
    if not isinstance(flags, list):
        raise ValueError(f"{FLAGS_PATH}: flags must be a list")
    return {flag["id"]: flag for flag in flags
            if isinstance(flag, dict) and isinstance(flag.get("id"), str)}


def _choice_ids(flag):
    choices = flag.get("choices", [])
    ids = {"default"}
    if isinstance(choices, list):
        ids.update(choice["id"] for choice in choices
                   if isinstance(choice, dict) and isinstance(choice.get("id"), str))
    return ids


def _overrides(config):
    experiments = config.setdefault("experiments", {})
    if not isinstance(experiments, dict):
        raise ValueError(f"{CONF_PATH}: experiments must be an object")
    flags = experiments.setdefault("flags", {})
    if not isinstance(flags, dict):
        raise ValueError(f"{CONF_PATH}: experiments.flags must be an object")
    return flags


def _stored_choice(flag, overrides):
    choice = overrides.get(flag["id"])
    if isinstance(choice, str) and choice.strip() in _choice_ids(flag):
        return choice.strip()
    return "default"


def _effective_choice(flag, overrides):
    choice = _stored_choice(flag, overrides)
    if choice != "default":
        return choice
    default = flag.get("default")
    return default if isinstance(default, str) and default else "disabled"


def get_choice(flag_id, *, fallback="disabled"):
    """Return the effective choice, using fallback if the flag is unavailable."""
    try:
        flag = _definitions().get(flag_id)
    except (OSError, ValueError):
        return fallback
    if flag is None:
        return fallback
    try:
        overrides = _overrides(_read_object(CONF_PATH))
    except (OSError, ValueError):
        overrides = {}
    return _effective_choice(flag, overrides)


def _update_overrides(flag_id=None, choice="default"):
    # The directory lock stays valid when the configuration file is replaced.
    directory = os.open(CONF_PATH.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        config = _read_object(CONF_PATH)
        overrides = _overrides(config)
        if flag_id is None:
            if not overrides:
                return
            overrides.clear()
        elif choice == "default":
            if flag_id not in overrides:
                return
            del overrides[flag_id]
        else:
            overrides[flag_id] = choice
        _write_atomic(CONF_PATH, json.dumps(config, indent=2, ensure_ascii=False) + "\n")
    finally:
        os.close(directory)


def _list_flags(definitions, overrides, as_json):
    flags = [dict(flag, current_choice=_stored_choice(flag, overrides),
                  effective_choice=_effective_choice(flag, overrides))
             for flag in definitions.values()]
    if as_json:
        print(json.dumps({"flags": flags}, indent=2, ensure_ascii=False))
        return
    if not flags:
        print("No Velocity flags are defined.")
        return

    for index, flag in enumerate(flags):
        if index:
            print()
        flag_id = flag["id"]
        name = flag.get("name")
        print(f"{name} ({flag_id})" if name and name != flag_id else flag_id)
        if flag.get("description"):
            print(f"  {flag['description']}")
        source = "default" if flag["current_choice"] == "default" else "override"
        print(f"  Effective choice: {flag['effective_choice']} ({source})")
        print(f"  Available choices: {', '.join(sorted(_choice_ids(flag)))}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    list_command = commands.add_parser("list", help="show definitions and current choices")
    list_command.add_argument("--json", action="store_true", help="print machine-readable JSON")
    commands.add_parser("get", help="print a flag's effective choice").add_argument("flag")
    set_command = commands.add_parser("set", help="set an override or reset it with default")
    set_command.add_argument("flag")
    set_command.add_argument("choice")
    commands.add_parser("reset", help="restore every flag to its default")
    args = parser.parse_args()

    try:
        if args.command == "reset":
            _update_overrides()
            print("All Velocity flags are set to their defaults.")
            return
        definitions = _definitions()
        if args.command == "list":
            _list_flags(definitions, _overrides(_read_object(CONF_PATH)), args.json)
            return
        flag = definitions.get(args.flag)
        if flag is None:
            raise ValueError(f"unknown flag: {args.flag}")
        if args.command == "get":
            print(_effective_choice(flag, _overrides(_read_object(CONF_PATH))))
        else:
            if args.choice not in _choice_ids(flag):
                raise ValueError(f"invalid choice for {args.flag}: {args.choice}")
            _update_overrides(args.flag, args.choice)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Velocity: {exc}\n")


if __name__ == "__main__":
    main()
