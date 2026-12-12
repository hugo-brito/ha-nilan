"""Set up a user-confirmed CTS400; a successful read does not identify a board."""

import posixpath
from ipaddress import ip_address
from typing import Any

import probatio as vol
from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_PORT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SerialPortSelector,
    TextSelector,
)
from homeassistant.util.network import is_host_valid
from modbus_connection import ModbusError

from .const import (
    CONF_CONFIRM,
    CONF_TRANSPORT,
    CONF_UNIT_ID,
    DEFAULT_PORT,
    DEFAULT_UNIT_ID,
    DOMAIN,
    SERIAL,
    TCP,
    connection_params,
    endpoint_id,
)
from .cts400 import CTS400, BoardError


def _address_selector(maximum: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(min=1, max=maximum, step=1, mode=NumberSelectorMode.BOX)
    )


USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_TRANSPORT, default=TCP): SelectSelector(
            SelectSelectorConfig(options=[TCP, SERIAL], translation_key="transport")
        ),
        vol.Required(CONF_CONFIRM, default=False): bool,
    }
)
UNIT_ID_SELECTOR = _address_selector(247)  # Unit 0 is a broadcast, never a target.
TCP_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): TextSelector(),
        vol.Required(CONF_PORT, default=DEFAULT_PORT): _address_selector(65535),
        vol.Required(CONF_UNIT_ID, default=DEFAULT_UNIT_ID): UNIT_ID_SELECTOR,
    }
)
SERIAL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_DEVICE): SerialPortSelector(),
        vol.Required(CONF_UNIT_ID, default=DEFAULT_UNIT_ID): UNIT_ID_SELECTOR,
    }
)


def _normalized_host(value: str) -> str | None:
    host = value.strip()
    if host.startswith("[") and host.endswith("]") and ":" in host:
        host = host[1:-1]
    try:
        return str(ip_address(host))
    except ValueError:
        return host.removesuffix(".").lower() if is_host_valid(host) else None


class NilanConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure one CTS400 Modbus unit."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Require model confirmation before collecting a link or doing any I/O."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_CONFIRM) is not True:
                errors[CONF_CONFIRM] = "confirmation_required"
            elif user_input[CONF_TRANSPORT] == SERIAL:
                return await self.async_step_serial()
            else:
                return await self.async_step_tcp()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_tcp(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure a Modbus TCP gateway."""
        return await self._async_link(TCP, TCP_SCHEMA, user_input)

    async def async_step_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure direct serial RTU."""
        return await self._async_link(SERIAL, SERIAL_SCHEMA, user_input)

    async def _async_link(
        self, transport: str, schema: vol.Schema, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**user_input, CONF_TRANSPORT: transport}
            # A NumberSelector returns floats. Never truncate a fractional
            # address and silently send commands to a different unit or port.
            address_fields = (
                (CONF_UNIT_ID, CONF_PORT) if transport == TCP else (CONF_UNIT_ID,)
            )
            for key in address_fields:
                if data[key].is_integer():
                    data[key] = int(data[key])
                else:
                    errors[key] = "not_integer"

            if transport == TCP:
                if (host := _normalized_host(data[CONF_HOST])) is None:
                    errors[CONF_HOST] = "invalid_host"
                else:
                    data[CONF_HOST] = host
            else:
                device = posixpath.normpath(data[CONF_DEVICE].strip())
                if not device.startswith("/dev/"):
                    errors[CONF_DEVICE] = "invalid_device"
                else:
                    data[CONF_DEVICE] = device

            if not errors:
                params = connection_params(data)
                unit_id = data[CONF_UNIT_ID]
                await self.async_set_unique_id(endpoint_id(params, unit_id))
                self._abort_if_unique_id_configured()

                try:
                    async with async_get_temporary_unit(
                        self.hass, params, unit_id
                    ) as unit:
                        await CTS400(unit).probe()
                except HomeAssistantError:
                    errors["base"] = "link_in_use"
                except (BoardError, ModbusError, OSError):
                    errors["base"] = "cannot_connect"
                else:
                    location = data[CONF_HOST if transport == TCP else CONF_DEVICE]
                    return self.async_create_entry(
                        title=f"Nilan CTS400 ({location}, unit {unit_id})", data=data
                    )

                # Do not reserve a failed probe's address for the rest of the flow.
                await self.async_set_unique_id(None)

        return self.async_show_form(
            step_id=transport,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )
