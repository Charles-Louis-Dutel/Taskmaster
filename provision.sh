#!/bin/bash

set -e

apt-get update
apt-get install -y --no-install-recommends python3 python3-venv nano

sudo -u vagrant python3 -m venv /home/vagrant/.venvs/taskmaster

sudo -u vagrant /home/vagrant/.venvs/taskmaster/bin/python \
    -m pip install -r /vagrant/requirements.txt