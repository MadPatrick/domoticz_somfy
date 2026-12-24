import sys
import types
import unittest
from pathlib import Path
from unittest import mock


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))


fake_domoticz = types.ModuleType("DomoticzEx")
fake_domoticz.Debug = lambda message: None
fake_domoticz.Debugging = lambda level: None
fake_domoticz.Error = lambda message: None
fake_domoticz.Heartbeat = lambda seconds: None
fake_domoticz.Log = lambda message: None
fake_domoticz.Status = lambda message: None
fake_domoticz.Configuration = lambda *args: {}
sys.modules.setdefault("DomoticzEx", fake_domoticz)


class FakeRequestException(Exception):
    pass


fake_requests = types.ModuleType("requests")
class FakeReadTimeout(FakeRequestException):
    pass


class FakeConnectionOnly(Exception):
    """Stands in for requests' ConnectionError when a test needs it to
    differ from the general RequestException."""


fake_requests.exceptions = types.SimpleNamespace(
    ConnectionError=FakeRequestException,
    RequestException=FakeRequestException,
)
sys.modules.setdefault("requests", fake_requests)

fake_urllib3 = types.ModuleType("urllib3")
fake_urllib3.exceptions = types.SimpleNamespace(
    InsecureRequestWarning=type("InsecureRequestWarning", (Warning,), {})
)
sys.modules.setdefault("urllib3", fake_urllib3)

import plugin
import tahoma
import tahoma_local
import utils


class FakeUnit:
    def __init__(self, name, nvalue=0, svalue="0"):
        self.Name = name
        self.nValue = nvalue
        self.sValue = svalue
        self.LastLevel = 0
        self.SignalLevel = 12
        self.BatteryLevel = 255
        self.Description = ""
        self.update_count = 0

    def Refresh(self):
        pass

    def Update(self, **kwargs):
        self.update_count += 1


class FakeDevice:
    def __init__(self, *units):
        self.Units = {index + 1: unit for index, unit in enumerate(units)}
        self.TimedOut = 0


class FakeLocalClient:
    def __init__(self, devices=None):
        self.logged_in = False
        self.token = None
        self._devices = devices or []

    def get_devices(self):
        return self._devices

    def get_gateways(self):
        return [{
            "gatewayId": "1237-0000-0000",
            "connectivity": {"status": "online", "protocolVersion": "1.0"},
            "mode": "ACTIVE",
        }]


class PluginTests(unittest.TestCase):
    def test_command_is_queued_without_touching_devices_before_startup(self):
        instance = plugin.BasePlugin()
        instance.devices_ready = False

        class DevicesMustNotBeRead:
            def __getitem__(self, key):
                raise AssertionError("Devices was accessed before startup completed")

        with mock.patch.object(plugin, "Devices", DevicesMustNotBeRead(), create=True):
            result = instance._dispatch_command("io://device", 1, "Open", 0, 0, None)

        self.assertFalse(result)
        self.assertEqual(1, len(instance._pending_commands))

    def test_local_startup_uses_stored_token_without_cloud_login(self):
        instance = plugin.BasePlugin()
        instance.local = True
        instance.local_ip_mode = True
        instance.tahoma = FakeLocalClient()
        instance.create_devices = mock.Mock()
        instance.create_connection_device = mock.Mock()
        instance.update_devices_status = mock.Mock()
        instance.update_connection_device = mock.Mock()
        instance._refresh_local_token = mock.Mock(
            side_effect=AssertionError("stored token must not trigger cloud token refresh")
        )

        with mock.patch.object(plugin, "getConfigItem", return_value="stored-token"), mock.patch.object(
            plugin, "Parameters", {"ResetToken": "false"}, create=True
        ):
            result = instance.setup_and_sync_devices("1234-5678-9012")

        self.assertTrue(result)
        self.assertEqual("stored-token", instance.tahoma.token)
        instance._refresh_local_token.assert_not_called()

    def test_on_start_completes_local_mode_with_stored_token(self):
        instance = plugin.BasePlugin()
        instance.load_config_txt = mock.Mock()
        instance.create_devices = mock.Mock()
        instance.create_connection_device = mock.Mock()
        instance.update_devices_status = mock.Mock()
        instance.update_connection_device = mock.Mock()
        local_client = FakeLocalClient()
        parameters = {
            "Version": "5.4.6",
            "ConnectionMode": "LocalIP",
            "Address": "192.0.2.10",
            "Gateway": "1234-5678-9012",
            "Port": "8443",
            "ResetToken": "false",
            "EnableDebug": "false",
        }

        with mock.patch.object(plugin, "Parameters", parameters, create=True), mock.patch.object(
            plugin, "SomfyBox", return_value=local_client
        ), mock.patch.object(plugin, "getConfigItem", return_value="stored-token"):
            result = instance.onStart()

        self.assertTrue(result)
        self.assertTrue(instance.enabled)
        self.assertTrue(instance.devices_ready)
        self.assertEqual("stored-token", local_client.token)

    def test_local_startup_refreshes_token_when_none_is_stored(self):
        instance = plugin.BasePlugin()
        instance.local = True
        instance.local_ip_mode = True
        instance.tahoma = FakeLocalClient()
        instance.create_devices = mock.Mock()
        instance.create_connection_device = mock.Mock()
        instance.update_devices_status = mock.Mock()
        instance.update_connection_device = mock.Mock()

        def set_refreshed_token(pin):
            instance.tahoma.token = "new-token"

        instance._refresh_local_token = mock.Mock(side_effect=set_refreshed_token)

        with mock.patch.object(plugin, "getConfigItem", return_value="0"), mock.patch.object(
            plugin, "Parameters", {"ResetToken": "false"}, create=True
        ):
            result = instance.setup_and_sync_devices("1234-5678-9012")

        self.assertTrue(result)
        self.assertEqual("new-token", instance.tahoma.token)
        instance._refresh_local_token.assert_called_once_with("1234-5678-9012")

    def test_empty_gateway_information_is_not_reported_as_an_error(self):
        instance = plugin.BasePlugin()
        instance.local = True
        instance.local_ip_mode = True
        instance.tahoma = FakeLocalClient()
        instance.tahoma.get_gateways = mock.Mock(return_value=[])
        instance.create_devices = mock.Mock()
        instance.create_connection_device = mock.Mock()
        instance.update_devices_status = mock.Mock()
        instance.update_connection_device = mock.Mock()

        with mock.patch.object(plugin, "getConfigItem", return_value="stored-token"), mock.patch.object(
            plugin, "Parameters", {"ResetToken": "false"}, create=True
        ), mock.patch.object(plugin.Domoticz, "Error") as error_log:
            result = instance.setup_and_sync_devices("1234-5678-9012")

        self.assertTrue(result)
        error_log.assert_not_called()

    def test_failed_startup_does_not_enable_heartbeat_processing(self):
        instance = plugin.BasePlugin()
        instance.load_config_txt = mock.Mock()
        parameters = {
            "Version": "5.4.6",
            "ConnectionMode": "LocalIP",
            "Address": "",
            "Mode3": "",
            "Port": "8443",
            "EnableDebug": "false",
        }

        with mock.patch.object(plugin, "Parameters", parameters, create=True):
            result = instance.onStart()

        self.assertFalse(result)
        self.assertFalse(instance.enabled)
        self.assertFalse(instance.devices_ready)

    def test_stop_disables_processing_and_device_access(self):
        instance = plugin.BasePlugin()
        instance.enabled = True
        instance.devices_ready = True

        instance.onStop()

        self.assertFalse(instance.enabled)
        self.assertFalse(instance.devices_ready)

    def test_open_closed_state_updates_the_domoticz_unit(self):
        instance = plugin.BasePlugin()
        instance.local = False
        instance.tahoma = types.SimpleNamespace()
        unit = FakeUnit("Gate", nvalue=1, svalue="100")
        device_id = "io://gate"
        devices = {device_id: FakeDevice(unit)}
        update = [{
            "deviceURL": device_id,
            "deviceClass": "Gate",
            "name": "DeviceState",
            "deviceStates": [{"name": "core:OpenClosedState", "value": "closed"}],
        }]

        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(update)

        self.assertEqual(0, unit.nValue)
        self.assertEqual("0", unit.sValue)
        self.assertEqual(1, unit.update_count)

    def test_zero_lux_replaces_the_previous_reading(self):
        instance = plugin.BasePlugin()
        instance.local = False
        instance.tahoma = types.SimpleNamespace()
        unit = FakeUnit("Light sensor", nvalue=3, svalue="25")
        device_id = "io://light"
        devices = {device_id: FakeDevice(unit)}
        update = [{
            "deviceURL": device_id,
            "deviceClass": "LightSensor",
            "name": "DeviceState",
            "deviceStates": [{"name": "core:LuminanceState", "value": 0}],
        }]

        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(update)

        self.assertEqual(3, unit.nValue)
        self.assertEqual("0", unit.sValue)
        self.assertEqual(1, unit.update_count)

    def test_debug_helpers_redact_authentication_secrets(self):
        self.assertEqual("***", plugin._mask_secret("Gateway", "1234-5678-9012"))
        self.assertEqual("***", plugin._mask_secret("Password", "secret"))
        self.assertEqual("192.0.2.1", plugin._mask_secret("Address", "192.0.2.1"))

        headers = {
            "Authorization": "Bearer secret",
            "Cookie": "session=secret",
            "Set-Cookie": "session=secret",
            "Content-Type": "application/json",
        }
        expected = {
            "Authorization": "***",
            "Cookie": "***",
            "Set-Cookie": "***",
            "Content-Type": "application/json",
        }
        self.assertEqual(expected, utils.masked_headers(headers))
        self.assertEqual("***", plugin._mask_secret("Username", "user@example.com"))

    def test_light_commands_send_on_and_off(self):
        instance = plugin.BasePlugin()
        instance.devices_ready = True
        instance.local = True
        sent = []
        instance.tahoma = types.SimpleNamespace(send_command=sent.append)
        device_id = "io://garage#2"
        instance._light_devices.add(device_id)
        devices = {device_id: FakeDevice(FakeUnit("Garage light"))}

        with mock.patch.object(plugin, "Devices", devices, create=True):
            self.assertTrue(instance._dispatch_command(device_id, 1, "On", 0, 0, None))
            self.assertTrue(instance._dispatch_command(device_id, 1, "Off", 0, 0, None))

        names = [data["actions"][0]["commands"][0]["name"] for data in sent]
        self.assertEqual(["on", "off"], names)

    def test_light_and_temperature_states_update_their_units(self):
        instance = plugin.BasePlugin()
        instance.local = False
        instance.tahoma = types.SimpleNamespace()
        light = FakeUnit("Garage light", nvalue=0, svalue="Off")
        temperature = FakeUnit("Remote temperature", nvalue=0, svalue="0")
        devices = {
            "io://garage#2": FakeDevice(light),
            "io://remote#2": FakeDevice(temperature),
        }
        instance._light_devices.add("io://garage#2")
        instance._temperature_devices.add("io://remote#2")
        update = [
            {
                "deviceURL": "io://garage#2",
                "name": "DeviceState",
                "deviceStates": [{"name": "core:OnOffState", "value": "on"}],
            },
            {
                "deviceURL": "io://remote#2",
                "name": "DeviceState",
                "deviceStates": [{"name": "core:TemperatureState", "value": 19.46}],
            },
        ]

        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(update)

        self.assertEqual((1, "On"), (light.nValue, light.sValue))
        self.assertEqual((0, "19.5"), (temperature.nValue, temperature.sValue))

    def test_temperature_state_is_ignored_for_covers(self):
        instance = plugin.BasePlugin()
        instance.local = False
        instance.tahoma = types.SimpleNamespace()
        unit = FakeUnit("Shutter", nvalue=1, svalue="100")
        devices = {"io://shutter": FakeDevice(unit)}
        update = [{
            "deviceURL": "io://shutter",
            "name": "DeviceState",
            "deviceStates": [{"name": "core:TemperatureState", "value": 21.0}],
        }]

        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(update)

        self.assertEqual("100", unit.sValue)
        self.assertEqual(0, unit.update_count)

    def test_filter_devices_accepts_io_lights_and_temperature_sensors(self):
        import utils

        def device(url, ui_class, states=()):
            return {
                "deviceURL": url,
                "label": url,
                "definition": {"uiClass": ui_class, "states": [{"qualifiedName": s} for s in states]},
            }

        data = [
            device("io://garage#2", "Light"),
            device("rts://light", "Light"),
            device("io://sensor#2", "TemperatureSensor"),
            device("io://remote#1", "RemoteController", ["core:TemperatureState"]),
            device("io://remote#3", "RemoteController"),
        ]
        urls = [d["deviceURL"] for d in utils.filter_devices(data)]
        self.assertEqual(["io://garage#2", "io://sensor#2", "io://remote#1"], urls)
        self.assertTrue(utils.is_temperature_device(data[3]))
        self.assertFalse(utils.is_temperature_device(data[0]))

    def test_ventilation_unit_sends_go_to_alias(self):
        instance = plugin.BasePlugin()
        instance.devices_ready = True
        instance.local = True
        sent = []
        instance.tahoma = types.SimpleNamespace(send_command=sent.append)
        device_id = "io://garage"
        instance._ventilation_aliases[device_id] = 55305
        device = FakeDevice(FakeUnit("Garage"))
        device.Units[5] = FakeUnit("Garage ventilation")

        with mock.patch.object(plugin, "Devices", {device_id: device}, create=True):
            self.assertTrue(instance._dispatch_command(device_id, 5, "On", 0, 0, None))

        command = sent[0]["actions"][0]["commands"][0]
        self.assertEqual({"name": "goToAlias", "parameters": [55305]}, command)

    def test_state_for_missing_unit_does_not_break_the_update(self):
        instance = plugin.BasePlugin()
        instance.local = False
        instance.tahoma = types.SimpleNamespace()
        pergola = FakeUnit("Pergola", nvalue=0, svalue="0")
        screen = FakeUnit("Screen", nvalue=0, svalue="0")
        devices = {
            "io://pergola": FakeDevice(pergola),
            "io://screen": FakeDevice(screen),
        }
        update = [
            {
                "deviceURL": "io://pergola",
                "name": "DeviceState",
                "deviceStates": [
                    {"name": "core:SlateOrientationState", "value": 40},
                    {"name": "core:ClosureState", "value": 0},
                ],
            },
            {
                "deviceURL": "io://screen",
                "name": "DeviceState",
                "deviceStates": [{"name": "core:ClosureState", "value": 25}],
            },
        ]

        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(update)

        self.assertEqual("100", pergola.sValue)
        self.assertEqual("75", screen.sValue)

    def test_error_in_one_device_does_not_stop_the_others(self):
        instance = plugin.BasePlugin()
        instance.local = False
        instance.tahoma = types.SimpleNamespace()
        screen = FakeUnit("Screen", nvalue=0, svalue="0")
        devices = {"io://broken": FakeDevice(FakeUnit("Broken")), "io://screen": FakeDevice(screen)}
        update = [
            {"deviceURL": "io://broken", "name": "DeviceState", "deviceStates": None},
            {
                "deviceURL": "io://screen",
                "name": "DeviceState",
                "deviceStates": [{"name": "core:ClosureState", "value": 25}],
            },
        ]

        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(update)

        self.assertEqual("75", screen.sValue)

    def test_device_sets_are_filled_on_first_poll_after_failed_startup(self):
        instance = plugin.BasePlugin()
        instance.enabled = True
        instance.local = True
        instance.connected = False
        instance.last_config_day = plugin.datetime.datetime.now().day
        instance.refresh_daily_data = mock.Mock()
        instance.update_devices_status = mock.Mock()
        instance.update_connection_device = mock.Mock()
        instance.create_devices = mock.Mock(
            side_effect=lambda devs: instance._known_urls.update(d["deviceURL"] for d in devs))
        instance._device_sync_pending = True
        devices = [{"deviceURL": "io://garage#2"}]
        instance.tahoma = FakeLocalClient(devices)
        instance.runCounter = 0

        instance.onHeartbeat()
        instance.runCounter = 0
        instance.onHeartbeat()

        instance.create_devices.assert_called_once_with(devices)
        self.assertFalse(instance._device_sync_pending)

    def test_reconnect_creates_new_token_when_stored_one_is_rejected(self):
        import exceptions

        instance = plugin.BasePlugin()
        instance.local = True
        client = FakeLocalClient()
        calls = []

        def get_devices():
            calls.append(client.token)
            if client.token == "revoked":
                raise exceptions.AuthenticationFailure("get devices")
            return []

        client.get_devices = get_devices
        instance.tahoma = client

        def refresh(pin):
            client.token = "fresh"

        instance._refresh_local_token = mock.Mock(side_effect=refresh)
        parameters = {"Gateway": "1234-5678-9012", "ResetToken": "false"}

        with mock.patch.object(plugin, "getConfigItem", return_value="revoked"), mock.patch.object(
            plugin, "Parameters", parameters, create=True
        ):
            instance._do_reconnect()

        instance._refresh_local_token.assert_called_once_with("1234-5678-9012")
        self.assertEqual(["revoked", "fresh"], calls)
        self.assertTrue(instance.connected)

    def test_local_web_login_succeeds_again_after_session_expired(self):
        box = tahoma_local.SomfyBox(ip="192.0.2.10")
        response = types.SimpleNamespace(status_code=200, cookies={"c": "1"}, headers={}, json=lambda: {})

        with mock.patch.object(tahoma_local.requests, "post", return_value=response, create=True):
            self.assertTrue(box.tahoma_login("user", "pass"))
            # Session expired while the logged-in flag is still set
            box._TahomaWebApi__expiry_date = tahoma_local.datetime.datetime.now() - tahoma_local.datetime.timedelta(days=1)
            self.assertFalse(box.logged_in)
            self.assertTrue(box.tahoma_login("user", "pass"))
        self.assertTrue(box.logged_in)

    def test_web_command_is_retried_once_after_expired_session(self):
        import exceptions

        instance = plugin.BasePlugin()
        instance.devices_ready = True
        instance.local = False
        state = {"logged_in": True, "logins": 0}
        sent = []

        def send_command(data):
            sent.append(data)
            if len(sent) == 1:
                state["logged_in"] = False
                raise exceptions.TahomaException("failed request during send command, check credentials: 401")

        def login():
            state["logins"] += 1
            state["logged_in"] = True

        class WebClient:
            logged_in = property(lambda self: state["logged_in"])

        instance.tahoma = WebClient()
        instance.tahoma.send_command = send_command
        instance._ensure_web_login = mock.Mock(side_effect=login)
        devices = {"io://screen": FakeDevice(FakeUnit("Screen"))}

        with mock.patch.object(plugin, "Devices", devices, create=True):
            self.assertTrue(instance._dispatch_command("io://screen", 1, "Open", 0, 0, None))

        self.assertEqual(2, len(sent))
        self.assertEqual(1, state["logins"])

    def test_token_reset_runs_once_while_setting_stays_yes(self):
        instance = plugin.BasePlugin()
        config = {}
        get = lambda key, default=None: config.get(key, default)
        put = lambda key, value: config.__setitem__(key, value)
        instance.tahoma = types.SimpleNamespace(
            logged_in=True, token="t1",
            generate_token=lambda pin: None, activate_token=lambda pin, token: None,
        )

        with mock.patch.object(plugin, "getConfigItem", side_effect=get), mock.patch.object(
            plugin, "setConfigItem", side_effect=put
        ):
            with mock.patch.object(plugin, "Parameters", {"ResetToken": "true"}, create=True):
                self.assertTrue(instance._token_reset_pending())
                instance._refresh_local_token("1234-5678-9012")
                self.assertFalse(instance._token_reset_pending())
            with mock.patch.object(plugin, "Parameters", {"ResetToken": "false"}, create=True):
                self.assertFalse(instance._token_reset_pending())
            with mock.patch.object(plugin, "Parameters", {"ResetToken": "true"}, create=True):
                # Setting it back to No and then Yes again allows a new reset
                self.assertTrue(instance._token_reset_pending())

    def test_failed_sun_refresh_is_retried_after_five_minutes(self):
        instance = plugin.BasePlugin()
        urlopen = mock.Mock(side_effect=OSError("connection refused"))

        with mock.patch.object(plugin.urllib.request, "urlopen", urlopen):
            instance.refresh_daily_data()
            instance.refresh_daily_data()

        self.assertEqual(1, urlopen.call_count)
        self.assertIsNone(instance._sun_refreshed_today)
        self.assertEqual("06:00", instance.last_sunrise)

        instance._sun_retry_at = plugin.datetime.datetime.now() - plugin.datetime.timedelta(seconds=1)
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"Sunrise": "08:15:00", "Sunset": "16:35:00"}'
        with mock.patch.object(plugin.urllib.request, "urlopen", return_value=response):
            instance.refresh_daily_data()

        self.assertEqual(("08:15", "16:35"), (instance.last_sunrise, instance.last_sunset))
        self.assertIsNotNone(instance._sun_refreshed_today)

    def test_missing_device_is_reported_once(self):
        instance = plugin.BasePlugin()
        update = [{"deviceURL": "io://deleted", "name": "DeviceState", "deviceStates": []}]

        with mock.patch.object(plugin, "Devices", {}, create=True), mock.patch.object(
            plugin.Domoticz, "Log"
        ) as log, mock.patch.object(plugin.Domoticz, "Error") as error:
            instance.update_devices_status(update)
            instance.update_devices_status(update)

        self.assertEqual(1, log.call_count)
        error.assert_not_called()

    def test_cycle_device_sends_cycle_for_any_press(self):
        instance = plugin.BasePlugin()
        instance.devices_ready = True
        instance.local = True
        sent = []
        instance.tahoma = types.SimpleNamespace(send_command=sent.append)
        device_id = "rts://1234-5678/16719584"
        instance._cycle_devices.add(device_id)
        devices = {device_id: FakeDevice(FakeUnit("Garage"))}

        with mock.patch.object(plugin, "Devices", devices, create=True):
            for command in ("On", "Open", "Close"):
                self.assertTrue(instance._dispatch_command(device_id, 1, command, 0, 0, None))

        commands = [data["actions"][0]["commands"][0] for data in sent]
        self.assertEqual([{"name": "cycle"}] * 3, commands)

    def test_is_cycle_device_only_without_open_close(self):
        import utils

        def device(*commands):
            return {"definition": {"commands": [{"commandName": c} for c in commands]}}

        self.assertTrue(utils.is_cycle_device(device("cycle", "openConfiguration", "test")))
        self.assertFalse(utils.is_cycle_device(device("cycle", "open", "close", "stop")))
        self.assertFalse(utils.is_cycle_device(device("open", "close")))

    def test_partial_alias_is_read_from_supported_aliases(self):
        import utils

        device = {"attributes": [{
            "name": "core:SupportedAliases",
            "type": 10,
            "value": [
                {"id": "1", "type": "favorite1", "features": ["openClose"]},
                {"id": "55305", "type": "partial", "features": ["openClose"]},
            ],
        }]}
        self.assertEqual(55305, utils.partial_alias(device))
        self.assertIsNone(utils.partial_alias({"attributes": []}))

    def test_rssi_is_mapped_to_signal_level(self):
        import utils

        self.assertEqual(9, utils.rssi_to_signal_level(88))
        self.assertEqual(5, utils.rssi_to_signal_level(52))
        self.assertEqual(10, utils.rssi_to_signal_level(130))
        self.assertEqual(0, utils.rssi_to_signal_level(-5))
        self.assertIsNone(utils.rssi_to_signal_level("n/a"))

    def test_rssi_state_sets_signal_level_on_all_units(self):
        instance = plugin.BasePlugin()
        instance.local = True
        instance.tahoma = types.SimpleNamespace()
        position = FakeUnit("Screen", nvalue=0, svalue="0")
        lowspeed = FakeUnit("Screen low speed", nvalue=0, svalue="0")
        device_id = "io://screen"
        devices = {device_id: FakeDevice(position, lowspeed)}
        update = [{
            "deviceURL": device_id,
            "deviceClass": "ExteriorScreen",
            "name": "DeviceState",
            "deviceStates": [{"name": "core:RSSILevelState", "value": 52}],
        }]

        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(update)
            instance.update_devices_status(update)

        self.assertEqual(5, position.SignalLevel)
        self.assertEqual(5, lowspeed.SignalLevel)
        self.assertEqual("Signal: 52%", position.Description)
        # The second, identical event does not write again
        self.assertEqual(1, position.update_count)
        self.assertEqual("0", position.sValue)

    def test_battery_values_are_mapped_to_battery_level(self):
        import utils

        self.assertEqual(80, utils.battery_to_level(80))
        self.assertEqual(80, utils.battery_to_level("80%"))
        self.assertEqual(100, utils.battery_to_level(130.0))
        self.assertEqual(100, utils.battery_to_level("full"))
        self.assertEqual(75, utils.battery_to_level("normal"))
        self.assertEqual(25, utils.battery_to_level("Low"))
        self.assertEqual(10, utils.battery_to_level("verylow"))
        self.assertEqual(5, utils.battery_to_level("critical"))
        self.assertIsNone(utils.battery_to_level("unknown"))
        self.assertIsNone(utils.battery_to_level(None))

    def _battery_update(self, states):
        instance = plugin.BasePlugin()
        instance.local = True
        position = FakeUnit("Shutter", nvalue=0, svalue="0")
        lowspeed = FakeUnit("Shutter low speed", nvalue=0, svalue="0")
        device_id = "io://shutter"
        devices = {device_id: FakeDevice(position, lowspeed)}
        update = [{
            "deviceURL": device_id,
            "deviceClass": "RollerShutter",
            "name": "DeviceState",
            "deviceStates": states,
        }]
        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(update)
            instance.update_devices_status(update)
        return position, lowspeed

    def test_battery_state_sets_battery_level_on_all_units(self):
        position, lowspeed = self._battery_update(
            [{"name": "core:BatteryState", "value": "low"}])

        self.assertEqual(25, position.BatteryLevel)
        self.assertEqual(25, lowspeed.BatteryLevel)
        # The second, identical poll does not write again
        self.assertEqual(1, position.update_count)
        self.assertEqual("0", position.sValue)

    def test_battery_percentage_wins_over_discrete_state(self):
        position, _ = self._battery_update([
            {"name": "core:BatteryState", "value": "normal"},
            {"name": "core:BatteryLevelState", "value": 62},
        ])

        self.assertEqual(62, position.BatteryLevel)

    def test_battery_states_pass_the_state_filter(self):
        import utils

        data = [{
            "deviceURL": "io://shutter",
            "definition": {"uiClass": "RollerShutter"},
            "states": [
                {"name": "core:BatteryLevelState", "value": 90},
                {"name": "core:BatteryDiscreteLevelState", "value": "good"},
                {"name": "core:NameState", "value": "Shutter"},
            ],
        }]

        names = [s["name"] for s in utils.filter_states(data)[0]["deviceStates"]]
        self.assertEqual(["core:BatteryLevelState", "core:BatteryDiscreteLevelState"], names)

    def test_signal_line_keeps_the_users_description(self):
        import utils

        self.assertEqual("Woonkamer\nSignal: 82%",
                         utils.description_with_signal("Woonkamer\nSignal: 60%", 82))
        self.assertEqual("Signal: 82%", utils.description_with_signal(None, 82))
        # The Dutch line from the first 5.5.2 build is replaced, not duplicated
        self.assertEqual("Signal: 82%", utils.description_with_signal("Signaal: 60%", 82))

    def test_status_state_toggles_timed_out(self):
        instance = plugin.BasePlugin()
        instance.local = True
        device_id = "io://screen"
        device = FakeDevice(FakeUnit("Screen"))
        devices = {device_id: device}

        def status(value):
            return [{
                "deviceURL": device_id,
                "name": "DeviceState",
                "deviceStates": [{"name": "core:StatusState", "value": value}],
            }]

        with mock.patch.object(plugin, "Devices", devices, create=True):
            instance.update_devices_status(status("unavailable"))
            self.assertEqual(1, device.TimedOut)
            instance.update_devices_status(status("available"))
            self.assertEqual(0, device.TimedOut)

    def test_startup_states_include_signal_and_status(self):
        import utils

        states = utils.filter_states([{
            "deviceURL": "io://screen",
            "definition": {"uiClass": "ExteriorScreen"},
            "states": [
                {"name": "core:ClosureState", "value": 0},
                {"name": "core:RSSILevelState", "value": 88},
                {"name": "core:StatusState", "value": "available"},
                {"name": "core:NameState", "value": "Erker_3"},
            ],
        }])
        names = [s["name"] for s in states[0]["deviceStates"]]
        self.assertEqual(["core:ClosureState", "core:RSSILevelState", "core:StatusState"], names)


    def _web_start_parameters(self):
        return {
            "Version": "5.5.4",
            "ConnectionMode": "Web",
            "Username": "user",
            "Password": "pass",
            "Gateway": "1234-5678-9012",
            "Port": "8443",
            "ResetToken": "false",
            "EnableDebug": "false",
        }

    def test_web_start_without_internet_keeps_plugin_enabled_and_retries(self):
        import exceptions

        instance = plugin.BasePlugin()
        instance.load_config_txt = mock.Mock()
        instance.create_connection_device = mock.Mock()
        instance.update_connection_device = mock.Mock()
        instance.setup_and_sync_devices = mock.Mock(return_value=True)
        web = types.SimpleNamespace(logged_in=False)
        web.tahoma_login = mock.Mock(side_effect=exceptions.LoginFailure("Network error during login"))

        with mock.patch.object(plugin, "Parameters", self._web_start_parameters(), create=True), \
                mock.patch.object(plugin.tahoma, "Tahoma", return_value=web):
            self.assertTrue(instance.onStart())
            self.assertTrue(instance.enabled)
            self.assertTrue(instance._setup_pending)
            instance.setup_and_sync_devices.assert_not_called()

            # Next heartbeat before the retry time: nothing happens
            instance.onHeartbeat()
            self.assertEqual(1, web.tahoma_login.call_count)

            # Internet is back: the retry completes the startup
            def login(user, password):
                web.logged_in = True
                return True

            web.tahoma_login = mock.Mock(side_effect=login)
            instance._setup_retry_at = 0
            instance.refresh_daily_data = mock.Mock()
            instance.tahoma.get_devices = mock.Mock(return_value=[])
            instance.onHeartbeat()

        self.assertFalse(instance._setup_pending)
        instance.setup_and_sync_devices.assert_called_once()

    def test_web_start_with_bad_credentials_is_not_retried(self):
        import exceptions

        instance = plugin.BasePlugin()
        instance.load_config_txt = mock.Mock()
        web = types.SimpleNamespace(logged_in=False)
        web.tahoma_login = mock.Mock(side_effect=exceptions.BadCredentials())

        with mock.patch.object(plugin, "Parameters", self._web_start_parameters(), create=True), \
                mock.patch.object(plugin.tahoma, "Tahoma", return_value=web):
            self.assertFalse(instance.onStart())
        self.assertFalse(instance.enabled)
        self.assertFalse(instance._setup_pending)

    def test_local_start_without_cloud_for_new_token_is_retried(self):
        import exceptions

        instance = plugin.BasePlugin()
        instance.local = True
        instance.local_ip_mode = True
        instance._pin = "1234-5678-9012"
        instance.tahoma = FakeLocalClient()
        instance.create_connection_device = mock.Mock()
        instance.update_connection_device = mock.Mock()
        instance._refresh_local_token = mock.Mock(side_effect=exceptions.LoginFailure("Network error during login"))

        with mock.patch.object(plugin, "getConfigItem", return_value="0"), mock.patch.object(
            plugin, "Parameters", {"ResetToken": "false"}, create=True
        ):
            with self.assertRaises(exceptions.LoginFailure):
                instance._run_setup()
            instance._retry_setup()

        self.assertTrue(instance._setup_pending)
        self.assertGreater(instance._setup_retry_at, plugin.time.time())

    def test_command_is_rejected_while_startup_is_pending(self):
        instance = plugin.BasePlugin()
        instance.devices_ready = True
        instance._setup_pending = True
        instance.tahoma = types.SimpleNamespace(send_command=mock.Mock())

        self.assertFalse(instance._dispatch_command("io://screen", 1, "Open", 0, 0, None))
        instance.tahoma.send_command.assert_not_called()
        self.assertEqual([], instance._pending_commands)

    def test_failed_reconnect_waits_and_logs_one_error(self):
        import exceptions

        instance = plugin.BasePlugin()
        instance.enabled = True
        instance.local = True
        instance.connected = True
        instance.last_config_day = plugin.datetime.datetime.now().day
        instance.refresh_daily_data = mock.Mock()
        instance.update_connection_device = mock.Mock()
        client = FakeLocalClient()
        client.get_devices = mock.Mock(side_effect=exceptions.TahomaException("Connection timed out"))
        instance.tahoma = client

        with mock.patch.object(plugin, "getConfigItem", return_value="stored-token"), mock.patch.object(
            plugin, "Parameters", {"Gateway": "1234-5678-9012", "ResetToken": "false"}, create=True
        ), mock.patch.object(plugin.Domoticz, "Error") as error_log:
            for _ in range(10):
                instance.runCounter = 0
                instance.onHeartbeat()

        # 10 polls + 1 reconnect attempt (the next one waits RETRY_MIN_SECS)
        self.assertEqual(11, client.get_devices.call_count)
        reconnect_errors = [c for c in error_log.call_args_list if "Reconnect failed" in c.args[0]]
        self.assertEqual(1, len(reconnect_errors))
        lost = [c for c in error_log.call_args_list if "Communication lost" in c.args[0]]
        self.assertEqual(1, len(lost))

    def test_devices_from_successful_reconnect_are_used(self):
        instance = plugin.BasePlugin()
        instance.local = True
        instance.connected = False
        instance._login_fail_count = 3
        devices = [{"deviceURL": "io://screen"}]
        instance.tahoma = FakeLocalClient(devices)

        with mock.patch.object(plugin, "getConfigItem", return_value="stored-token"), mock.patch.object(
            plugin, "Parameters", {"Gateway": "1234-5678-9012", "ResetToken": "false"}, create=True
        ):
            self.assertEqual(devices, instance._maybe_reconnect())
        self.assertEqual(0, instance._login_fail_count)

    def test_web_get_devices_does_not_sleep_after_last_attempt(self):
        import exceptions

        client = tahoma.Tahoma()
        client.cookie = "session=1"
        with mock.patch.object(tahoma.requests, "get", side_effect=FakeRequestException("timed out"), create=True), \
                mock.patch.object(tahoma.time, "sleep") as sleep:
            with self.assertRaises(exceptions.TooManyRetries):
                client.get_devices()
        self.assertEqual([mock.call(2), mock.call(4)], sleep.call_args_list)

    def test_web_get_devices_does_not_retry_a_read_timeout(self):
        import exceptions

        client = tahoma.Tahoma()
        client.cookie = "session=1"
        get = mock.Mock(side_effect=FakeReadTimeout("read timed out"))
        with mock.patch.object(tahoma.requests, "get", get, create=True), \
                mock.patch.object(tahoma.requests.exceptions, "ConnectionError", FakeConnectionOnly), \
                mock.patch.object(tahoma.time, "sleep") as sleep:
            with self.assertRaises(exceptions.TahomaException):
                client.get_devices()
        self.assertEqual(1, get.call_count)
        sleep.assert_not_called()

    def test_bad_credentials_stop_the_reconnect(self):
        import exceptions

        instance = plugin.BasePlugin()
        instance.local = True
        instance._login_fail_count = 3
        client = FakeLocalClient()
        client.get_devices = mock.Mock(side_effect=exceptions.AuthenticationFailure("get devices"))
        instance.tahoma = client
        instance._refresh_local_token = mock.Mock(side_effect=exceptions.BadCredentials())

        with mock.patch.object(plugin, "getConfigItem", return_value="stored-token"), mock.patch.object(
            plugin, "Parameters", {"Gateway": "1234-5678-9012", "ResetToken": "false"}, create=True
        ), mock.patch.object(plugin.Domoticz, "Error") as error_log:
            instance._maybe_reconnect()
            instance._next_reconnect_at = 0.0
            instance._maybe_reconnect()

        self.assertEqual(1, instance._refresh_local_token.call_count)
        self.assertTrue(instance._reconnect_stopped)
        self.assertEqual(1, len([c for c in error_log.call_args_list if "Reconnect stopped" in c.args[0]]))

    def test_local_command_with_revoked_token_reconnects_and_retries(self):
        import exceptions

        instance = plugin.BasePlugin()
        instance.devices_ready = True
        instance.local = True
        instance.connected = True
        client = FakeLocalClient()
        client.send_command = mock.Mock(side_effect=[exceptions.AuthenticationFailure("send command"), {}])
        instance.tahoma = client
        instance._do_reconnect = mock.Mock(side_effect=lambda: setattr(instance, "connected", True))
        devices = {"io://screen": FakeDevice(FakeUnit("Screen"))}

        with mock.patch.object(plugin, "Devices", devices, create=True):
            self.assertTrue(instance._dispatch_command("io://screen", 1, "Open", 0, 0, None))
        self.assertEqual(2, client.send_command.call_count)
        instance._do_reconnect.assert_called_once()

    def test_update_device_skips_a_missing_unit(self):
        devices = {"io://light": FakeDevice()}
        with mock.patch.object(plugin, "Devices", devices, create=True):
            plugin.UpdateDevice("io://light", 1, 1, "On")  # must not raise

    def test_token_call_network_error_is_a_tahoma_exception(self):
        import exceptions

        box = tahoma_local.SomfyBox("1234-5678-9012")
        with mock.patch.object(tahoma_local.requests, "get", side_effect=FakeRequestException("refused"), create=True):
            with self.assertRaises(exceptions.TahomaException) as ctx:
                box.generate_token("1234-5678-9012")
        self.assertIn("generate token", str(ctx.exception))

    def test_device_added_to_the_box_is_created_while_running(self):
        instance = plugin.BasePlugin()
        instance.connected = True
        instance.update_devices_status = mock.Mock()
        instance.update_connection_device = mock.Mock()
        instance.create_devices = mock.Mock(
            side_effect=lambda devs: instance._known_urls.update(d["deviceURL"] for d in devs))
        instance._known_urls = {"io://screen", "io://deleted-in-domoticz"}

        def device(url):
            return {"deviceURL": url, "label": url, "definition": {"uiClass": "ExteriorScreen"}, "states": []}

        new = device("io://new-screen")
        instance._apply_poll([device("io://screen"), device("io://deleted-in-domoticz"), new])
        instance._apply_poll([device("io://screen"), new])

        instance.create_devices.assert_called_once_with([new])

    def test_token_reset_removes_only_older_domoticz_tokens(self):
        instance = plugin.BasePlugin()
        client = types.SimpleNamespace(
            get_tokens=mock.Mock(return_value=[
                {"label": "Domoticz token", "uuid": "old-1", "gatewayCreationTime": 1},
                {"label": "Domoticz token", "uuid": "new", "gatewayCreationTime": 3},
                {"label": "Home Assistant", "uuid": "other-app", "gatewayCreationTime": 2},
                {"label": "Domoticz token", "uuid": "old-2", "gatewayCreationTime": 2},
            ]),
            delete_token=mock.Mock(),
        )
        instance.tahoma = client

        instance._delete_old_tokens("1234-5678-9012", "new")

        deleted = sorted(c.args[1] for c in client.delete_token.call_args_list)
        self.assertEqual(["old-1", "old-2"], deleted)

    def test_token_cleanup_keeps_newest_without_known_uuid(self):
        instance = plugin.BasePlugin()
        client = types.SimpleNamespace(
            get_tokens=mock.Mock(return_value=[
                {"label": "Domoticz token", "uuid": "a", "gatewayCreationTime": 5},
                {"label": "Domoticz token", "uuid": "b", "gatewayCreationTime": 9},
            ]),
            delete_token=mock.Mock(),
        )
        instance.tahoma = client

        instance._delete_old_tokens("1234-5678-9012", None)

        client.delete_token.assert_called_once_with("1234-5678-9012", "a")

    def test_api_modules_log_through_domoticz(self):
        for name in ("plugin", "tahoma", "tahoma_local", "utils"):
            source = (REPOSITORY_ROOT / (name + ".py")).read_text(encoding="utf-8")
            self.assertNotIn("import logging", source, name)

    def test_pod_is_not_created_as_device(self):
        devices = utils.filter_devices([
            {"deviceURL": "internal://1234-5678-9012/pod/0", "label": "Box",
             "definition": {"uiClass": "Pod", "commands": []}, "states": []},
            {"deviceURL": "io://1234/1", "label": "Screen",
             "definition": {"uiClass": "ExteriorScreen", "commands": []}, "states": []},
        ])
        self.assertEqual(["io://1234/1"], [d["deviceURL"] for d in devices])


if __name__ == "__main__":
    unittest.main()
