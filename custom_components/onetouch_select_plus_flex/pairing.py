"""Pair a OneTouch meter through the local BlueZ adapter."""

import asyncio
from uuid import uuid4

from dbus_fast.aio import MessageBus
from dbus_fast.constants import BusType
from dbus_fast.errors import DBusError
from dbus_fast.service import ServiceInterface, method

_BLUEZ = "org.bluez"
_BLUEZ_ROOT = "/org/bluez"
_DEVICE = "org.bluez.Device1"


class PairingSession(ServiceInterface):
    """Provide the passkey to BlueZ for one meter and one setup flow."""

    def __init__(self, device_path: str) -> None:
        super().__init__("org.bluez.Agent1")
        self._device_path = device_path
        self._agent_path = f"/onetouch/pairing_{uuid4().hex}"
        loop = asyncio.get_running_loop()
        self._pin: asyncio.Future[int] = loop.create_future()
        self._ready = asyncio.Event()

    async def wait_until_ready(self) -> None:
        """Wait for a passkey request or for pairing to finish."""
        await self._ready.wait()

    def submit(self, pin: int) -> None:
        """Use the code entered by the user."""
        if not self._pin.done():
            self._pin.set_result(pin)

    @method()
    async def RequestPasskey(self, device: "o") -> "u":  # noqa: F821, N802
        """Handle the meter's request for the PIN displayed on its screen."""
        if device != self._device_path:
            raise DBusError("org.bluez.Error.Rejected", "Unexpected device")
        self._ready.set()
        return await self._pin

    @method()
    def Cancel(self):  # noqa: N802
        """Handle cancellation from BlueZ."""

    @method()
    def Release(self):  # noqa: N802
        """Handle release from BlueZ."""

    async def pair(self) -> str | None:
        """Pair the device and return a config flow error key on failure."""
        bus = None
        try:
            async with asyncio.timeout(35):
                bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
                meter = bus.get_proxy_object(
                    _BLUEZ, self._device_path,
                    await bus.introspect(_BLUEZ, self._device_path),
                )
                properties = meter.get_interface("org.freedesktop.DBus.Properties")
                if (await properties.call_get(_DEVICE, "Paired")).value:
                    return None

                root = bus.get_proxy_object(
                    _BLUEZ, _BLUEZ_ROOT, await bus.introspect(_BLUEZ, _BLUEZ_ROOT)
                )
                manager = root.get_interface("org.bluez.AgentManager1")
                bus.export(self._agent_path, self)
                await manager.call_register_agent(self._agent_path, "KeyboardOnly")
                await meter.get_interface(_DEVICE).call_pair()
                return None
        except TimeoutError:
            return "pairing_timeout"
        except DBusError as exc:
            if exc.type == "org.bluez.Error.AlreadyExists":
                return None
            if exc.type in (
                "org.bluez.Error.AuthenticationCanceled",
                "org.bluez.Error.AuthenticationTimeout",
            ):
                return "pairing_timeout"
            return "pairing_failed"
        except OSError:
            return "pairing_failed"
        finally:
            self._ready.set()
            if not self._pin.done():
                self._pin.cancel()
            if bus is not None:
                # BlueZ removes this connection's agent when its bus name goes away.
                bus.disconnect()
