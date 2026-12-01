"""Unit tests for destructive-command detection (Requirement 6.1)."""
from __future__ import annotations

import pytest

from agent.homelab.safety import is_destructive


@pytest.mark.parametrize(
    "cmd",
    [
        "rm -r /var/data",
        "rm -f file",
        "rm -fr /",
        "rm -v -rf /srv",
        "rm --recursive --force /x",
        "RM -RF /x",
        "mkfs /dev/sdb",
        "mkfs.xfs /dev/sdb1",
        "dd if=/dev/zero of=/dev/nvme0n1 bs=1M",
        "echo hi && shutdown -h now",
        "poweroff",
        "sudo systemctl reboot",
        "init 0",
        "iptables -F",
        "nft flush ruleset",
        "firewall-cmd --reload",
        "userdel -r bob",
        "usermod -aG sudo bob",
        "passwd root",
        "sed -i 's/yes/no/' /etc/ssh/sshd_config",
        "wipefs -a /dev/sda",
        "parted /dev/sda rm 1",
        "chmod -R 777 /",
        "cat /dev/zero > /dev/sda",
    ],
)
def test_destructive_variants_detected(cmd):
    assert is_destructive(cmd)


@pytest.mark.parametrize(
    "cmd",
    [
        "",
        "ls -la /etc",
        "df -h",
        "docker ps",
        "systemctl status sshd",
        "rm file.txt",
        "grep rebooted /var/log/syslog",
        "dd if=/dev/sda | head -c 512",
        "chmod 644 file",
        "cat /etc/ssh/ssh_config",
        "echo format",
        "journalctl -u nginx --since today",
    ],
)
def test_benign_commands_not_detected(cmd):
    assert not is_destructive(cmd)
