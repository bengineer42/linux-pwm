"""Hardware PWM on Linux via the sysfs interface at ``/sys/class/pwm``.

Board-agnostic: works on any Linux system whose kernel exposes a PWM chip,
including the Raspberry Pi, BeagleBone and most i.MX/Rockchip SBCs.

The implementation lives in :mod:`linux_pwm.sysfs`. That module name leaves
room for a ``chardev`` backend should the proposed ``/dev/pwmchipN`` uapi
land in mainline.
"""

from linux_pwm.sysfs import (
    PWMChip,
    PWMChannel,
    PWMError,
    duty_cycle_to_pulse_ns,
    duty_ratio_to_pulse_ns,
    pwm_signal_to_timings,
    pwm_timings_to_signal,
)

__version__ = "0.1.0"

__all__ = [
    "PWMChip",
    "PWMChannel",
    "PWMError",
    "__version__",
    "duty_cycle_to_pulse_ns",
    "duty_ratio_to_pulse_ns",
    "pwm_signal_to_timings",
    "pwm_timings_to_signal",
]
