"""Set up a OneTouch meter using its Bluetooth address."""

import re

import voluptuous as vol

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS


class OneTouchConfigFlow(ConfigFlow, domain="onetouch_select_plus_flex"):
    """Configure one entry per meter."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Accept a MAC from a BLE scan if automatic discovery is unavailable."""
        errors = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            if re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="OneTouch Select Plus Flex", data={CONF_ADDRESS: address}
                )
            errors[CONF_ADDRESS] = "invalid_address"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): str}),
            errors=errors,
        )

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Offer to configure a meter advertising the OneTouch service."""
        self._address = discovery_info.address.upper()
        await self.async_set_unique_id(self._address)
        self._abort_if_unique_id_configured()
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Confirm the discovered meter."""
        if user_input is not None:
            return self.async_create_entry(
                title="OneTouch Select Plus Flex", data={CONF_ADDRESS: self._address}
            )
        return self.async_show_form(
            step_id="confirm", description_placeholders={"address": self._address}
        )
