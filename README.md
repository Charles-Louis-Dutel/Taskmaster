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

## Project status

Under development.