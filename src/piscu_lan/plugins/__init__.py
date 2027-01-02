"""Plugins: extras that come with PiSCU-LAN and that the operator switches on in the web interface.

Only what is listed in KINDS exists: nothing is loaded from a file, because this program can key the
transmitter and read the saved logins.
"""

from .amplifier import Amplifier
from .base import Plugin, PluginError
from .dashboard import Dashboard
from .genius import AntennaGenius
from .manager import Plugins
from .meister import AntennaMeister
from .rotator import Rotator

#: The plugins there are, by the key that the settings and the page use.
KINDS: dict[str, type[Plugin]] = {kind.key: kind for kind in (AntennaGenius, AntennaMeister)}

__all__ = ["KINDS", "Amplifier", "Dashboard", "Plugin", "PluginError", "Plugins", "Rotator"]
