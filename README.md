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
