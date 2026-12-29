"""Connection settings for the Nilan CTS400 (ES1077)."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_PORT, Platform
from modbus_connection import ModbusSerialParams, ModbusTcpParams

DOMAIN = "nilan_modbus"
MODEL = "CTS400 (ES1077)"
PLATFORMS = (
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.FAN,
    Platform.NUMBER,
    Platform.BUTTON,
    Platform.SWITCH,
)

CONF_TRANSPORT = "transport"
CONF_UNIT_ID = "unit_id"
CONF_CONFIRM = "confirm_cts400"
TCP = "tcp"
SERIAL = "serial"
DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 30
POLL_INTERVAL = timedelta(seconds=60)


def connection_params(data: Mapping[str, Any]) -> ModbusTcpParams | ModbusSerialParams:
    """Describe the link. Home Assistant owns the actual connection."""
    if data[CONF_TRANSPORT] == TCP:
        # MBAP framing, not a transparent RTU-over-TCP tunnel.
        return ModbusTcpParams(host=data[CONF_HOST], port=data[CONF_PORT])
    if data[CONF_TRANSPORT] == SERIAL:
        return ModbusSerialParams(
            device=data[CONF_DEVICE],
            baudrate=19200,
            bytesize=8,
            parity="E",
            stopbits=1,
            framer="rtu",
        )
    raise ValueError("Unsupported CTS400 transport")


def endpoint_id(params: ModbusTcpParams | ModbusSerialParams, unit_id: int) -> str:
    """Identify an addressed unit, not just its shared gateway."""
    if isinstance(params, ModbusTcpParams):
        host = f"[{params.host}]" if ":" in params.host else params.host
        return f"tcp://{host}:{params.port}#{unit_id}"
    return f"serial:{params.device}#{unit_id}"
