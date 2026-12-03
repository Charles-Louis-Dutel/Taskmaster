# Taskmaster — 42

Taskmaster is a UNIX process supervision and job control program inspired by Supervisor.

## Environment

- Debian 12 (Bookworm)
- Python 3.11
- PyYAML 6.0.4
- Vagrant
- VirtualBox

## Prerequisites

- Git
- Vagrant
- VirtualBox
- Internet connection for initial setup
- Sufficient disk space and permissions to run a virtual machine

## Installation

```bash
vagrant up
```

The virtual machine and Python dependencies are automatically configured by the provisioning script.

## Usage

```bash
vagrant ssh
cd /vagrant
source ~/.venvs/taskmaster/bin/activate
python src/main.py
```

## Virtual machine management

```bash
vagrant up
vagrant ssh
vagrant halt
vagrant provision
vagrant destroy
```


## Configuration

Taskmaster uses a YAML configuration file to define
the programs managed by the supervisor.

### Usage

```bash
python src/main.py config/example.yaml
```

### Minimal configuration

```yaml
programs:
    sleeper:
        cmd: "/bin/sleep 300"
```

Only `cmd` is mandatory. All other parameters
have default values.

### Configuration parameters

| Parameter | Type | Default | Description |
|---|---|---|---|
| cmd | string | Required | Command to execute |
| numprocs | integer | 1 | Number of process instances |
| autostart | boolean | true | Start automatically |
| autorestart | string | unexpected | Restart policy |
| exitcodes | integer or list | [0] | Expected exit codes |
| starttime | integer | 1 | Minimum successful startup time in seconds |
| startretries | integer | 3 | Maximum startup retries |
| stopsignal | string | TERM | Signal used to stop a process |
| stoptime | integer | 10 | Graceful shutdown timeout in seconds |
| stdout | string or null | null | Standard output destination |
| stderr | string or null | null | Standard error destination |
| env | mapping | {} | Additional environment variables |
| workingdir | string | / | Working directory |
| umask | integer | 022 | Process file creation mask |

### Validation

The configuration loader rejects:

- Invalid YAML syntax
- Invalid configuration structure
- Missing mandatory parameters
- Unknown parameters
- Incorrect parameter types
- Invalid parameter values
- Duplicate YAML keys
- Null characters in commands and paths

Configuration values are normalized before being
stored in Python dataclasses.

### Tests

Run the configuration test suite from the repository root:

```bash
python -m unittest discover -s tests -v
```


## Process Management

The `src/process.py` module implements individual process management
using Python's standard library.

### Features

- Process creation using `subprocess.Popen`.
- Command parsing using `shlex`.
- Non-blocking process monitoring.
- PID and exit code tracking.
- Custom environment variables.
- Configurable working directory and umask.
- Standard output and error redirection or disposal.
- Process launch error handling.
- Configurable graceful termination signal.
- Forced termination after a configurable timeout.
- Process group isolation.
- Child process cleanup.
- Monotonic time measurement.

### Process States

| State | Description |
|-------|-------------|
| STOPPED | Process is inactive or intentionally stopped. |
| STARTING | Process is running but has not reached starttime. |
| RUNNING | Process has successfully started. |
| STOPPING | A termination request has been sent. |
| EXITED | Process terminated after a successful start. |
| BACKOFF | Process failed to start successfully. |
| FATAL | Startup retries have been exhausted (reserved for the supervisor). |

### Design

Each ManagedProcess instance manages a single child process.
Automatic restart policies, startup retry limits and multiple
process instances are handled by the supervisor.

Process monitoring relies on periodic non-blocking polling.
State transitions therefore depend on the monitoring frequency.

Signals are sent to the process group while the managed child
is tracked. Complete cleanup of detached descendants is not
guaranteed.

### Tests

Run all tests:

    python -m unittest discover -s tests -v

Run process management tests:

    python -m unittest discover -s tests -p "test_process.py" -v
