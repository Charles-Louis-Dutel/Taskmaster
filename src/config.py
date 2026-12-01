from dataclasses import dataclass

import yaml


DEFAULT_PROGRAM_CONFIG = {
    "numprocs": 1,
    "autostart": True,
    "autorestart": "unexpected",
    "exitcodes": [0],
    "starttime": 1,
    "startretries": 3,
    "stopsignal": "TERM",
    "stoptime": 10,
    "stdout": None,
    "stderr": None,
    "env": {},
    "workingdir": "/",
    "umask": 0o022,
}


class ConfigError(Exception):
    pass


class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        mapping = {}

        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)

            try:
                duplicate = key in mapping
            except TypeError as error:
                raise ConfigError(f"Invalid YAML mapping key: {key!r}") from error
            
            if duplicate:
                raise ConfigError(f"Duplicate YAML key {key!r} " f"at line {key_node.start_mark.line + 1}")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping
            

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


def _validate_int(name: str, key: str, value: object, minimum: int, maximum: int | None = None) -> int:
    if type(value) is not int:
        raise ConfigError(f"Program '{name}': '{key}' must be an integer")
    if value < minimum:
        raise ConfigError(f"Program '{name}': '{key}' must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"Program '{name}': '{key}' must be <= {maximum}")
    return value


def _validate_str(name: str, key: str, value: object) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"Program '{name}': '{key}' must be a string")
    if not value.strip():
        raise ConfigError(f"Program '{name}': '{key}' must be a non-empty string")
    if "\0" in value:
        raise ConfigError(f"Program '{name}': '{key}' must not contain null characters")
    return value


def _validate_bool(name: str, key: str, value: object) -> bool:
    if type(value) is not bool:
        raise ConfigError(f"Program '{name}': '{key}' must be a boolean")
    return value


def _validate_exitcodes(name: str, key: str, value: object) -> list[int]:
    exit_codes = []
    if not isinstance(value, list):
        exit_codes.append(_validate_int(name, key, value, 0, 255))
    else:
        exit_codes_set = set()
        for element in value:
            exit_codes_set.add(_validate_int(name, key, element, 0, 255))
        exit_codes = sorted(exit_codes_set)
    return exit_codes


def _validate_stopsignal(name: str, value: object) -> str:
    stopsignal = _validate_str(name, "stopsignal", value).upper()

    if not stopsignal.startswith("SIG"):
        stopsignal = "SIG" + stopsignal

    allowed_signals = {
        "SIGTERM", "SIGINT", "SIGQUIT",
        "SIGHUP", "SIGUSR1", "SIGUSR2"
    }

    if stopsignal not in allowed_signals:
        raise ConfigError(
            f"Program '{name}': invalid stopsignal '{stopsignal}'"
        )

    return stopsignal


def _validate_output(name: str, key: str, value: object) -> str | None:
    if value is None:
        return None

    return _validate_str(name, key, value)


def _validate_env(name: str, value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ConfigError(f"Program '{name}': 'env' must be a mapping")

    env = {}
    for key, element in value.items():
        if not isinstance(key, str) or not key or "=" in key or "\0" in key:
            raise ConfigError(
                f"Program '{name}': invalid environment variable name {key!r}"
            )

        if type(element) not in (str, int, float, bool):
            raise ConfigError(
                f"Program '{name}': invalid value for environment variable '{key}'"
            )

        element = str(element)

        if "\0" in element:
            raise ConfigError(
                f"Program '{name}': null character in environment variable '{key}'"
            )
        env[key] = element
    return env



def validate_program(program_name: str, program_data: dict) -> ProgramConfig:
    allowed_keys = set(DEFAULT_PROGRAM_CONFIG) | {"cmd"}
    unknown_keys = set(program_data) - allowed_keys
    if unknown_keys:
        raise ConfigError(f"Program '{program_name}': unknown parameters: {unknown_keys}")
    
    if "cmd" not in program_data:
        raise ConfigError(f"Program '{program_name}': missing parameters: cmd")

    program_data = DEFAULT_PROGRAM_CONFIG | program_data

    cmd = _validate_str(program_name, "cmd", program_data["cmd"])
    numprocs = _validate_int(program_name, "numprocs", program_data["numprocs"], 1)
    autostart = _validate_bool(program_name, "autostart", program_data["autostart"])
    autorestart = _validate_str(program_name, "autorestart", program_data["autorestart"])
    if autorestart not in {"always", "never", "unexpected"}:
        raise ConfigError(f"Program '{program_name}': autorestart parameter must be 'always', 'never' or 'unexpected'")
    exitcodes = _validate_exitcodes(program_name, "exitcodes", program_data["exitcodes"])
    starttime = _validate_int(program_name, "starttime", program_data["starttime"], 0)
    startretries = _validate_int(program_name, "startretries", program_data["startretries"], 0)
    stopsignal = _validate_stopsignal(program_name, program_data["stopsignal"])
    stoptime = _validate_int(program_name, "stoptime", program_data["stoptime"], 0)
    stdout = _validate_output(program_name, "stdout", program_data["stdout"])
    stderr = _validate_output(program_name, "stderr", program_data["stderr"])
    env = _validate_env(program_name, program_data["env"])
    workingdir = _validate_str(program_name, "workingdir", program_data["workingdir"])
    umask = _validate_int(program_name, "umask", program_data["umask"], 0, 0o777)

    return ProgramConfig(cmd=cmd, numprocs=numprocs, autostart=autostart, autorestart=autorestart,
        exitcodes=exitcodes, starttime=starttime, startretries= startretries, stopsignal=stopsignal,
        stoptime=stoptime, stdout=stdout, stderr=stderr, env=env, workingdir=workingdir, umask=umask)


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


def load_config(path: str) -> TaskmasterConfig:
    try:
        with open(path, "r", encoding="utf-8") as file:
            data = yaml.load(file, Loader=UniqueKeyLoader)
            validate_structure(data)
            programs: dict[str, ProgramConfig] = {}
            for program_name, program_data in data["programs"].items():
                programs[program_name] = validate_program(program_name, program_data)
            return TaskmasterConfig(programs=programs)
    except OSError as error:
        raise ConfigError(f"Cannot read configuration: '{path}': {error}") from error
    except UnicodeError as error:
        raise ConfigError(f"Unicode error from configuration '{path}': {error}") from error
    except yaml.YAMLError as error:
        raise ConfigError(f"YAML parsing error from configuration '{path}': {error}") from error