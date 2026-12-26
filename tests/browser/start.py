"""Start Home Assistant without its 10 second pause between two requested readings."""

import sys

from homeassistant.__main__ import main
from homeassistant.helpers import update_coordinator

update_coordinator.REQUEST_REFRESH_DEFAULT_COOLDOWN = 0
sys.exit(main())
