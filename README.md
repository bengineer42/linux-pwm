# linux-pwm

Hardware PWM from Python on Linux, driven through the kernel's sysfs interface
at `/sys/class/pwm`. No dependencies, no compiled extension, no root daemon.

This library works on any board whose kernel exposes
a PWM chip including **Raspberry Pi**, **BeagleBone**, **Rockchip** and **i.MX**.

**Status: alpha.** Exercised on a Raspberry Pi driving two channels at 20 kHz
across a 0–100 % duty sweep. No automated test suite yet.

## Use

```python
from linux_pwm import PWMChannel

with PWMChannel(0) as pwm:                  # exports the channel, opens the fds
    pwm.start(frequency=20_000, duty_cycle=40.0)
    pwm.set_duty_cycle(65.0)
# leaving the block sets duty to 0, disables the output and closes the fds
```

Without the context manager you own the lifecycle:

```python
pwm = PWMChannel(0)
pwm.start(frequency=20_000)                 # enabled at 0 % until you set a duty
pwm.set_duty_cycle(65.0)
pwm.stop()                                  # duty 0, output disabled
pwm.unexport()                              # stop, close fds, release the channel
```

Several channels on one chip share a single `PWMChip`:

```python
from linux_pwm import PWMChip

with PWMChip(0) as chip:
    print(chip.npwm)                        # channels this chip provides
    pwm0 = chip.create_channel(0)
    pwm1 = chip.create_channel(1)
```

### Setting the waveform

The same signal has two parameterisations:

| Pair                   | Method                              | Units       |
| ---------------------- | ----------------------------------- | ----------- |
| frequency + duty cycle | `set_signal(frequency, duty_cycle)` | Hz, percent |
| period + pulse width   | `set_timings(period_ns, pulse_ns)`  | nanoseconds |

The second is what the kernel actually takes. Note that the sysfs attribute
named `duty_cycle` holds the **pulse width in nanoseconds**, not a ratio — this
library exposes that as `pulse_ns` and reserves `duty_cycle` for the percentage.

Single-value setters: `set_frequency`, `set_duty_cycle` (0–100), `set_duty_ratio`
(0.0–1.0). Read-only state: `frequency`, `period_ns`, `pulse_ns`, `duty_cycle`,
`duty_ratio`, `enabled`.

### Adopting an existing channel

sysfs channels outlive the process that exported them. If a previous run crashed,
its channel is still exported — possibly still running. Constructing a
`PWMChannel` adopts it rather than failing, and tells you so:

```python
pwm = PWMChannel(0)
if pwm.adopted:
    print(f"inherited: enabled={pwm.enabled} duty={pwm.duty_cycle:.1f}%")
    pwm.stop()
```

**The kernel's sysfs interface has no ownership model.** It cannot tell you
whether another live process is driving the same channel, and any process with
write access can unexport a channel out from under you. `adopted` reports what
was found, not who owns it. (The newer `/dev/pwmchipN` character device API
solves this with an exclusive fd lease; this library does not use it yet.)

### Caching

By default `cache_fs=True`: state is read once at construction and thereafter
tracked in memory, so `period_ns` and friends cost nothing. Pass
`cache_fs=False` to re-read sysfs on every property access — slower, but correct
if something outside your process is also writing the channel.

## Raspberry Pi setup

Enable the PWM channels in `/boot/firmware/config.txt` (`/boot/config.txt` on
releases before Bookworm) and reboot:

```
dtoverlay=pwm-2chan
```

### Running without sudo

Raspberry Pi OS ships a udev rule that hands the PWM sysfs nodes to the `gpio`
group, so you only need to be a member of it:

```sh
ls -l /sys/class/pwm/pwmchip0/export   # confirm which group owns the nodes
sudo usermod -aG gpio "$USER"          # add yourself to it
newgrp gpio                            # apply to this shell, or log out and back in
```

Group membership is established at login, so `newgrp` (or a fresh session) is
required — `usermod` alone will not affect a shell that is already running.

On a distro that ships no such rule, add one:

```sh
sudo tee /etc/udev/rules.d/99-pwm.rules >/dev/null <<'EOF'
SUBSYSTEM=="pwm", ACTION!="remove", PROGRAM="/bin/sh -c 'chgrp -R gpio /sys%p && chmod -R g=u /sys%p'"
EOF
sudo groupadd -f gpio
sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=pwm
```

Export is asynchronous — the kernel creates the channel directory and _then_
emits the uevent that triggers this rule, so `PWMChannel` retries until the
attributes become writable. By default it waits indefinitely; pass `timeout=`
to bound it.

Note that the chip number is not stable across boards or kernel versions —
`pwmchip0` on a Pi 4 is not necessarily `pwmchip0` on a Pi 5. Check
`/sys/class/pwm/` if construction fails with `FileNotFoundError`.

## Errors

`PWMError` subclasses `OSError`, so `except OSError` catches everything this
library raises, including the `PermissionError` and `FileNotFoundError` it lets
through untouched. `PWMBusyError` (channel claimed by another consumer) and
`PWMChannelNotFoundError` (index beyond `npwm`) cover the two kernel errnos with
no builtin equivalent. Argument validation raises `ValueError`.

## Licence

MIT.
