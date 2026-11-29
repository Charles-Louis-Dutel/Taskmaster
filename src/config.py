from dataclasses import dataclass

import yaml


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class ProgramConfig:
    cmd: str
    numprocs: int
    autostart: bool
    autorestart: str
    exitcodes: list[int]
    starttime: int
    startretries: int
    stopsignal: str
    stoptime: int
    stdout: str | None
    stderr: str | None
    env: dict[str, str]
    workingdir: str
    umask: int


@dataclass(frozen=True)
class TaskmasterConfig:
    programs: dict[str, ProgramConfig]


def validate_structure(data: object) -> None:
    if not isinstance(data, dict):
        raise ConfigError("Configuration root must be a mapping")
    if "programs" not in data:
            raise ConfigError("Missing required key 'programs'")
    if len(data) != 1:
        raise ConfigError("Unknown configuration root keys")
    if not isinstance(data["programs"], dict):
        raise ConfigError("programs must be a mapping")
    for name, program in data["programs"].items():
        if not isinstance(name, str) or not name.strip():
            raise ConfigError("Program name must be a non-empty string")
        if not isinstance(program, dict):
            raise ConfigError(f"Program {name} configuration must be a mapping")


def load_config(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as file:
            data = yaml.safe_load(file)
            validate_structure(data)
            return data
    except OSError as error:
        raise ConfigError(f"Cannot read configuration: '{path}': {error}") from error
    except UnicodeError as error:
        raise ConfigError(f"Unicode error from configuration '{path}': {error}") from error
    except yaml.YAMLError as error:
        raise ConfigError(f"YAML parsing error from configuration '{path}': {error}") from error


if __name__ == "__main__":
    #print(load_config("config/example.yaml"))
    #print(load_config("config/inexistant.yaml"))
    #print(load_config("config/"))
    print(load_config("config/err.yaml"))
    