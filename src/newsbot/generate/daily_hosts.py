"""Compatibility wrapper around the canonical host registry."""

from newsbot.hosts import (
    VOICE_DAYI,
    VOICE_MIZAI,
    HostPair,
    HostProfile,
    build_host_guidance,
    build_host_output_rule,
    get_daily_host_pair,
    resolve_report_host_pair,
    select_daily_host_pair,
    serialize_host_pair,
)

__all__ = [
    "HostPair",
    "HostProfile",
    "VOICE_DAYI",
    "VOICE_MIZAI",
    "build_host_guidance",
    "build_host_output_rule",
    "get_daily_host_pair",
    "resolve_report_host_pair",
    "select_daily_host_pair",
    "serialize_host_pair",
]
