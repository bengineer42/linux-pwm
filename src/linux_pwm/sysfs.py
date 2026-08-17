from __future__ import annotations

import os
import time
from errno import EBUSY, ENODEV

PWM_PATH = "/sys/class/pwm"


class PWMError(OSError): ...


class PWMBusyError(PWMError):
    def __init__(
        self, channel: int, message: str = "", filename: str | None = None
    ) -> None:
        detail = f"PWM channel {channel} is busy"
        if message:
            detail += f" — {message}"
        super().__init__(EBUSY, detail, filename)


class PWMChannelNotFoundError(PWMError):
    def __init__(
        self, channel: int, message: str = "", filename: str | None = None
    ) -> None:
        detail = f"PWM channel {channel} not found"
        if message:
            detail += f" — {message}"
        super().__init__(ENODEV, detail, filename)


class SysfsInt:
    _path: str
    _fd: int = -1

    def __init__(self, path: str, flags: int) -> None:
        self._path = path
        self._fd = os.open(path, flags)

    @property
    def path(self) -> str:
        return self._path

    def write(self, value: int) -> int:
        return os.pwrite(self._fd, b"%d\n" % value, 0)

    def read(self) -> int:
        return int(os.pread(self._fd, 32, 0).split()[0])

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def __del__(self) -> None:
        self.close()

    def __enter__(self) -> SysfsInt:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class PWMChip:
    _chip: int
    _path: str
    _export_fs: SysfsInt
    _unexport_fs: SysfsInt
    _npwm_fs: SysfsInt

    def __init__(self, chip: int = 0, path: str = PWM_PATH) -> None:
        self._chip = chip
        self._path = os.path.join(path, f"pwmchip{chip}")
        self._export_fs = SysfsInt(os.path.join(self._path, "export"), os.O_WRONLY)
        self._unexport_fs = SysfsInt(os.path.join(self._path, "unexport"), os.O_WRONLY)
        self._npwm_fs = SysfsInt(os.path.join(self._path, "npwm"), os.O_RDONLY)

    def export(self, channel: int) -> bool:
        try:
            self._export_fs.write(channel)
            return True
        except OSError as e:
            path = self._export_fs.path
            if e.errno == EBUSY:
                if os.path.isdir(self.channel_path(channel)):
                    return False
                raise PWMBusyError(channel, "claimed by another consumer", path) from e
            if e.errno == ENODEV:
                raise PWMChannelNotFoundError(
                    channel, f"chip has {self.npwm} channels", path
                ) from e
            raise

    def unexport(self, channel: int) -> None:
        self._unexport_fs.write(channel)

    def create_channel(self, channel: int) -> PWMChannel:
        return PWMChannel(channel, self)

    def channel_path(self, channel: int) -> str:
        return os.path.join(self._path, f"pwm{channel}")

    @property
    def npwm(self) -> int:
        return self._npwm_fs.read()

    def close(self) -> None:
        self._export_fs.close()
        self._unexport_fs.close()
        self._npwm_fs.close()

    @property
    def path(self) -> str:
        return self._path

    def __enter__(self) -> PWMChip:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"<PWMChip {self._chip} at {self._path}>"


def duty_cycle_to_pulse_ns(period_ns: int, duty_cycle: float) -> int:
    if not (0.0 <= duty_cycle <= 100.0):
        raise ValueError("Duty cycle must be between 0 and 100")
    return int(period_ns * duty_cycle / 100.0)


def duty_ratio_to_pulse_ns(period_ns: int, duty_ratio: float) -> int:
    if not (0.0 <= duty_ratio <= 1.0):
        raise ValueError("Duty ratio must be between 0 and 1")
    return int(period_ns * duty_ratio)


def frequency_to_period_ns(frequency: float) -> int:
    if frequency <= 0:
        raise ValueError("Frequency must be greater than 0")
    return int(1e9 / frequency)


def pwm_ratio_to_timings(frequency: float, duty_ratio: float) -> tuple[int, int]:
    period_ns = frequency_to_period_ns(frequency)
    pulse_ns = duty_ratio_to_pulse_ns(period_ns, duty_ratio)
    return period_ns, pulse_ns


def pwm_signal_to_timings(frequency: float, duty_cycle: float) -> tuple[int, int]:
    period_ns = frequency_to_period_ns(frequency)
    pulse_ns = duty_cycle_to_pulse_ns(period_ns, duty_cycle)
    return period_ns, pulse_ns


def pwm_timings_to_signal(period_ns: int, pulse_ns: int) -> tuple[float, float]:
    if period_ns <= 0:
        raise ValueError("Period must be greater than 0")
    if pulse_ns > period_ns:
        raise ValueError("Pulse width must be less than or equal to period")
    if pulse_ns < 0:
        raise ValueError("Pulse width must be greater than or equal to 0")
    duty_cycle = pulse_ns / period_ns * 100.0
    frequency = 1e9 / period_ns
    return (
        frequency,
        duty_cycle,
    )


class PWMChannel:
    _chip: PWMChip
    _pwm_path: str
    _channel: int
    _enabled: bool = False
    _period_ns: int = 0
    _pulse_ns: int = 0
    _adopted: bool = False
    enable_fs: SysfsInt
    period_fs: SysfsInt
    pulse_fs: SysfsInt
    cache_fs: bool = True

    def __init__(
        self,
        channel: int,
        chip: PWMChip | int = 0,
        cache_fs: bool = True,
        timeout: float | None = None,
    ) -> None:
        self._channel = channel
        self._chip = PWMChip(chip) if isinstance(chip, int) else chip
        self._pwm_path = self._chip.channel_path(self._channel)
        self.cache_fs = cache_fs
        self._setup(timeout=timeout)
        self.read_state()

    def _setup(self, timeout: float | None = None) -> None:
        try:
            self._setup_fs()
            self._adopted = True
        except FileNotFoundError:
            self.export(timeout=timeout)

    def read_state(self) -> None:
        self.read_enable()
        self.read_period_ns()
        self.read_pulse_ns()

    def _setup_fs(self) -> None:
        self.enable_fs = SysfsInt(os.path.join(self._pwm_path, "enable"), os.O_RDWR)
        self.period_fs = SysfsInt(os.path.join(self._pwm_path, "period"), os.O_RDWR)
        self.pulse_fs = SysfsInt(os.path.join(self._pwm_path, "duty_cycle"), os.O_RDWR)

    def _try_setup_fs(self) -> bool:
        try:
            self._setup_fs()
            return True
        except (FileNotFoundError, PermissionError):
            return False

    def close(self) -> None:
        for attr in ("enable_fs", "period_fs", "pulse_fs"):
            fs: SysfsInt | None = getattr(self, attr, None)
            if fs is not None:
                fs.close()

    def export(self, timeout: float | None = None) -> bool:
        newly_exported = self._chip.export(self._channel)
        self._adopted = not newly_exported
        self.wait_for_export(timeout=timeout)
        if not newly_exported:
            self.read_state()
        return newly_exported

    def unexport(self) -> None:
        self.stop()
        self.close()
        self._chip.unexport(self._channel)

    def wait_for_export(self, timeout: float | None = None) -> None:
        start_time = time.perf_counter()
        while not self._try_setup_fs():
            if timeout is not None and time.perf_counter() - start_time > timeout:
                self._setup_fs()
            time.sleep(0.01)

    def enable(self) -> None:
        self.enable_fs.write(1)
        self._enabled = True

    def disable(self) -> None:
        self.enable_fs.write(0)
        self._enabled = False

    def write_period_ns(self, period_ns: int) -> None:
        self.period_fs.write(period_ns)
        self._period_ns = period_ns

    def write_pulse_ns(self, pulse_ns: int) -> None:
        self.pulse_fs.write(pulse_ns)
        self._pulse_ns = pulse_ns

    def read_enable(self) -> bool:
        self._enabled = self.enable_fs.read() == 1
        return bool(self._enabled)

    def read_period_ns(self) -> int:
        self._period_ns = self.period_fs.read()
        return self._period_ns

    def read_pulse_ns(self) -> int:
        self._pulse_ns = self.pulse_fs.read()
        return self._pulse_ns

    @property
    def enabled(self) -> bool:
        if not self.cache_fs:
            self.read_enable()
        return self._enabled

    @property
    def period_ns(self) -> int:
        if not self.cache_fs:
            self.read_period_ns()
        return self._period_ns

    @property
    def pulse_ns(self) -> int:
        if not self.cache_fs:
            self.read_pulse_ns()
        return self._pulse_ns

    @property
    def duty_cycle(self) -> float:
        return self.duty_ratio * 100.0

    @property
    def duty_ratio(self) -> float:
        period_ns = self.period_ns
        return self.pulse_ns / period_ns if period_ns > 0 else 0.0

    @property
    def frequency(self) -> float:
        period_ns = self.period_ns
        return 1e9 / period_ns if period_ns > 0 else 0.0

    @property
    def adopted(self) -> bool:
        return self._adopted

    def pause(self) -> None:
        self.disable()

    def resume(self) -> None:
        self.enable()

    def start(self, frequency: float, duty_cycle: float = 0.0) -> None:
        self.set_signal(frequency, duty_cycle)
        self.enable()

    def start_with_ratio(self, frequency: float, duty_ratio: float = 0.0) -> None:
        self.set_signal(frequency, duty_ratio * 100.0)
        self.enable()

    def start_with_timings(self, period_ns: int, pulse_ns: int) -> None:
        self.set_timings(period_ns, pulse_ns)
        self.enable()

    def stop(self) -> None:
        self.set_duty_cycle(0)
        self.disable()

    def set_signal(self, frequency: float, duty_cycle: float) -> None:
        period_ns, pulse_ns = pwm_signal_to_timings(frequency, duty_cycle)
        self._set_timings(period_ns, pulse_ns)

    def set_signal_with_ratio(self, frequency: float, duty_ratio: float) -> None:
        if frequency <= 0.0:
            raise ValueError("Frequency must be greater than 0 Hz")
        if not (0.0 <= duty_ratio <= 1.0):
            raise ValueError("Duty ratio must be between 0 and 1")
        period_ns = int(1e9 / frequency)
        pulse_ns = duty_ratio_to_pulse_ns(period_ns, duty_ratio)
        self._set_timings(period_ns, pulse_ns)

    def set_timings(self, period_ns: int, pulse_ns: int) -> None:
        if period_ns <= 0:
            raise ValueError("Period must be greater than 0 ns")
        if pulse_ns > period_ns:
            raise ValueError("Pulse width must be less than or equal to period")
        if pulse_ns < 0:
            raise ValueError("Pulse width must be greater than or equal to 0 ns")
        self._set_timings(period_ns, pulse_ns)

    def _set_timings(self, period_ns: int, pulse_ns: int) -> None:
        current_period_ns = self.period_ns
        if period_ns > current_period_ns:
            self.write_period_ns(period_ns)
            self.write_pulse_ns(pulse_ns)
        else:
            self.write_pulse_ns(pulse_ns)
            self.write_period_ns(period_ns)

    def set_duty_cycle(self, duty_cycle: float) -> None:
        if not (0.0 <= duty_cycle <= 100.0):
            raise ValueError("Duty cycle must be between 0 and 100")
        self.write_pulse_ns(self.duty_cycle_to_pulse_ns(duty_cycle))

    def set_duty_ratio(self, duty_ratio: float) -> None:
        if not (0.0 <= duty_ratio <= 1.0):
            raise ValueError("Duty ratio must be between 0 and 1")
        self.write_pulse_ns(self.duty_ratio_to_pulse_ns(duty_ratio))

    def set_frequency(self, frequency: float) -> None:
        if frequency <= 0.0:
            raise ValueError("Frequency must be greater than 0 Hz")

        period_ns = int(1e9 / frequency)
        duty_ratio = self.duty_ratio
        pulse_ns = duty_ratio_to_pulse_ns(period_ns, duty_ratio)
        self._set_timings(period_ns, pulse_ns)

    def duty_cycle_to_pulse_ns(self, duty_cycle: float) -> int:
        return duty_cycle_to_pulse_ns(self.period_ns, duty_cycle)

    def duty_ratio_to_pulse_ns(self, duty_ratio: float) -> int:
        return duty_ratio_to_pulse_ns(self.period_ns, duty_ratio)

    def __enter__(self) -> PWMChannel:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()
        self.close()
