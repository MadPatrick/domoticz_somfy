###################################################################################
# Tahoma/Connexoon IO blind plugin
#
#
# All credits for the plugin are for Nonolk, who is the origin plugin creator
#
#
###################################################################################
"""
<plugin key="tahomaIO" name="Somfy Tahoma or Connexoon plugin" author="MadPatrick" version="5.5.5" externallink="https://github.com/MadPatrick/domoticz_somfy">
    <description>
        <h2>Somfy TaHoma / Connexoon</h2>
        <p><strong>Version:</strong> 5.5.5</p>
        <p>Connects Domoticz to a Somfy TaHoma or Connexoon gateway through the local API or legacy web API.</p>
        <h3>Features</h3>
        <ul>
            <li>Controls roller shutters, screens, awnings, pergolas, windows, garage doors and gates.</li>
            <li>Supports Venetian blind position and slat orientation controls.</li>
            <li>Supports luminance sensors and RTS devices.</li>
            <li>Shows the battery level of battery-powered io devices.</li>
            <li>Provides local IP, local PIN and web connection modes with automatic token management.</li>
            <li>Creates a connection-status device and automatically reconnects after communication failures.</li>
            <li>Uses separate day, night and temporary polling intervals with sunrise and sunset awareness.</li>
        </ul>
        <h3>Configuration</h3>
        <p>Local IP mode is recommended. Enable Developer Mode on the gateway, enter the gateway PIN and local IP address, and keep port 8443 unless the gateway uses a different port.</p>
        <p>Advanced polling, sunrise, sunset and Domoticz API settings are available in <code>config.txt</code> (copy <code>config.txt.example</code> to start).</p>
    </description>
    <params>
        <param field="Username" label="Username" width="200px" required="true" default="">
            <description>
                <h4 style="margin:4px 0 6px 0;">Connection</h4>
            </description>
        </param>
        <param field="Password" label="Password" width="200px" required="true" default="" password="true"/>
        <param field="ConnectionMode" label="Connection" width="150px">
            <description><br/>Local IP is recommended because Somfy is deprecating legacy web access.</description>
            <options>
                <option label="Web" value="Web"/>
                <option label="Local PIN" value="Local"/>
                <option label="Local IP" value="LocalIP" default="true"/>
            </options>
        </param>
        <param field="Gateway" label="Gateway PIN" width="175px" required="true" default="1234-1234-1234">
            <description>
                <h4 style="margin:14px 0 6px 0; border-top:1px solid #ccc; padding-top:8px;">Gateway</h4>
            </description>
        </param>
        <param field="Address" label="Local IP address" width="175px" default=""/>
        <param field="Port" label="Gateway port" width="100px" required="true" default="8443"/>
        <param field="ResetToken" label="Reset local API token" width="100px">
            <description>
                <h4 style="margin:14px 0 6px 0; border-top:1px solid #ccc; padding-top:8px;">Maintenance</h4>
            </description>
            <options>
                <option label="No" value="false" default="true"/>
                <option label="Yes" value="true" />
            </options>
        </param>
        <param field="CreateMyDevice" label="Create 'my' devices" width="100px">
            <description>
                <h4 style="margin:14px 0 6px 0; border-top:1px solid #ccc; padding-top:8px;">Devices</h4>
                Adds a push button per screen that moves it to its stored 'my' position.
            </description>
            <options>
                <option label="No" value="false" default="true"/>
                <option label="Yes" value="true"/>
            </options>
        </param>
        <param field="EnableDebug" type="boolean" label="Debug" default="false">
            <description>
                <h4 style="margin:14px 0 6px 0; border-top:1px solid #ccc; padding-top:8px;">Logging</h4>
            </description>
        </param>
    </params>
</plugin>
"""

# Tahoma/Connexoon IO blind plugin
import DomoticzEx as Domoticz
import json
import exceptions
import time
import datetime
import tahoma
import os
import math
from tahoma_local import SomfyBox
import utils
import urllib.request
import ipaddress

_CONNECTION_DEVICE_ID = "connection_indicator"
# Label of the local API tokens this plugin creates (see tahoma_local.activate_token)
TOKEN_LABEL = "Domoticz token"

class BasePlugin:
    # How long (seconds) a command received before the Devices dictionary is
    # ready (e.g. while onStart is still logging in / syncing devices) is
    # held for retry before being dropped.
    PENDING_COMMAND_MAX_AGE_SECS = 120
    # Waiting time between retries of a failed startup or reconnect; doubles
    # after every failure up to the maximum.
    RETRY_MIN_SECS = 60
    RETRY_MAX_SECS = 900

    def __init__(self):
        self.enabled = False
        # Tracks whether startup has completed far enough for DomoticzEx's
        # Devices mapping to be used safely. Keep this separate from `enabled`,
        # which controls heartbeat processing and connection recovery.
        self.devices_ready = False
        self.runCounter = 0
        self.local = False
        self.local_ip_mode = False  # True when ConnectionMode == "LocalIP"

        # Commands received before Devices was ready, queued for retry on the
        # next onHeartbeat tick(s). Each entry: (DeviceId, Unit, Command, Level, Hue, first_seen_ts).
        self._pending_commands = []

        # deviceURLs of io lights (garage door drive lights) and temperature
        # sensors; filled by create_devices(), used to route commands/states.
        self._light_devices = set()
        self._temperature_devices = set()
        # deviceURL -> goToAlias id of the ventilation ("partial") position
        self._ventilation_aliases = {}
        # True while the device list could not be fetched at startup; the
        # sets above are then empty and are filled on the first good poll.
        self._device_sync_pending = False
        # deviceURLs reported by the box but missing in Domoticz (logged once)
        self._missing_devices = set()
        # deviceURLs that create_devices() has handled; a URL the box reports
        # that is not in here is a device added to the box after the start
        self._known_urls = set()
        # deviceURLs of sequential devices that only accept "cycle" (e.g. RTS
        # garage door module rts:GarageDoor4TRTSComponent): open/stop/close/stop
        self._cycle_devices = set()

        # Device / mode tracking
        self._last_mode = None

        # Sunrise/sunset / daily refresh
        self.last_sunrise = None
        self.last_sunset = None
        self.sun_refresh_time = "02:15"  # Fallback, same as config.txt.example
        # After a failed sunrise/sunset fetch: when to try again, and whether
        # the failure was already logged as an error
        self._sun_retry_at = None
        self._sun_error_logged = False
        self._last_logged_sunrise = None
        self._last_logged_sunset = None
        self.last_interval = None

        # Domoticz / polling defaults
        self.domoticz_host = "127.0.0.1"
        self.domoticz_port = "8080"
        self.dayInterval = 30
        self.nightInterval = 900
        self.sunriseDelay = 30
        self.sunsetDelay = 60
        self.temp_delay = 10
        self.temp_time  = 60

        self.temp_interval_end = time.time()

        self.connected = None  # None = unknown, True = connected, False = error
        self._last_error = ""
        self._temp_log_active = False
        self._sun_refreshed_today = None  # date of the last sunrise/sunset refresh
        self._gateway_info = {}

        # Startup that failed for a temporary reason (no internet, box or
        # Somfy cloud unreachable) is retried from onHeartbeat instead of
        # leaving the plugin disabled until it is restarted.
        self._setup_pending = False
        self._setup_retry_at = 0.0
        self._setup_backoff = self.RETRY_MIN_SECS
        self._pin = None

        # Login failure tracking / auto-reconnect
        self._login_fail_count = 0
        self._max_login_failures = 3  # number of consecutive failures before a reconnect is attempted
        # A failed reconnect waits longer each time (up to RETRY_MAX_SECS),
        # and only the first failure of an outage is logged as an error.
        self._next_reconnect_at = 0.0
        self._reconnect_backoff = self.RETRY_MIN_SECS
        self._reconnect_error_logged = False
        # Set when the Somfy account rejected the username/password during a
        # reconnect: retrying could get the account blocked, so reconnects
        # stop until the plugin is restarted with new credentials.
        self._reconnect_stopped = False

    def _read_int_parameter(self, field, default, minimum=None, maximum=None):
        raw = Parameters.get(field, "")
        if raw is None or str(raw).strip() == "":
            return default
        try:
            value = int(raw)
            if minimum is not None and value < minimum:
                raise ValueError
            if maximum is not None and value > maximum:
                raise ValueError
            return value
        except (TypeError, ValueError):
            Domoticz.Error(
                f"Invalid {field} value '{raw}'. Using default {default}."
            )
            return default

    def _read_migrated_parameter(self, field, legacy_field, default=""):
        """Read a named setting, falling back to its former ModeX field.

        Empty defaults on the new settings make existing Domoticz hardware
        configurations continue to work until they are saved with the new
        field names.
        """
        raw = Parameters.get(field, "")
        if raw is None or str(raw).strip() == "":
            raw = Parameters.get(legacy_field, "")
        if raw is None or str(raw).strip() == "":
            return default
        return raw

    def _read_migrated_boolean_parameter(self, field, legacy_field, default=False, extra_truthy=()):
        raw = Parameters.get(field, "").strip()
        if not raw:
            raw = Parameters.get(legacy_field, "")
        truthy = {"true", "1", "yes", "on"} | {v.lower() for v in extra_truthy}
        return str(raw).strip().lower() in truthy

    def _read_gateway_pin(self):
        """Return the configured Gateway PIN with safe 5.3.x -> 5.4.x migration.

        In 5.3.x the PIN lived in the reserved Address field. In 5.4.0 a new
        Gateway setting was introduced with the placeholder 1234-1234-1234.
        Domoticz can expose that default before the new setting has actually
        been filled in, which previously prevented the real legacy Address
        PIN from being used. Prefer a real new PIN, otherwise use a legacy
        Address value only when it is not an IP address.
        """
        placeholder = "1234-1234-1234"
        new_pin = str(Parameters.get("Gateway", "") or "").strip()
        legacy_address = str(Parameters.get("Address", "") or "").strip()

        if new_pin and new_pin != placeholder:
            return new_pin

        if legacy_address and legacy_address != placeholder:
            try:
                ipaddress.ip_address(legacy_address)
            except ValueError:
                return legacy_address

        return new_pin

    def _read_local_ip(self):
        """Local IP address: the 'Address' field name is reused here, but for
        hardware configured before this rename the 'Address' column still
        holds the *old* Gateway PIN value (e.g. '1234-1234-1234'), not an IP -
        that column is only ever re-saved with the new meaning once someone
        opens and saves this hardware's settings again. So the current
        'Address' value is only trusted when it actually parses as an IP
        address; otherwise fall back to the old 'Mode3' field, which is
        where the local IP used to be stored."""
        raw = Parameters.get("Address", "").strip()
        if raw:
            try:
                ipaddress.ip_address(raw)
                return raw
            except ValueError:
                pass
        return Parameters.get("Mode3", "").strip()

    def _read_config_int(self, key, raw, default, minimum=None, maximum=None):
        try:
            value = int(raw)
            if minimum is not None and value < minimum:
                raise ValueError
            if maximum is not None and value > maximum:
                raise ValueError
            return value
        except (TypeError, ValueError):
            Domoticz.Error(
                f"Invalid {key} value in config.txt: '{raw}'. Using default {default}."
            )
            return default

    def onStart(self):
        """
        Plugin initialization.
        Sets up logging, polling intervals, sunrise/sunset delays,
        and TEMP_DELAY / TEMP_TIME from config.txt.
        """
        self.enabled = False
        self.devices_ready = False
        Domoticz.Log(f"Starting Plugin version {Parameters['Version']}")

        # --- Logging setup ---
        if self._read_migrated_boolean_parameter("EnableDebug", "Mode6", False, extra_truthy=("Debug",)):
            Domoticz.Debugging(2)
            DumpConfigToLog()

        # --- Enable heartbeat ---
        Domoticz.Heartbeat(1)

        # --- Load all settings from config.txt (includes polling intervals) ---
        self.load_config_txt(log=True)

        # --- Set initial runCounter for heartbeat ---
        self.runCounter = self.dayInterval

        self.last_config_day = datetime.datetime.now().day

        # --- Connect to Tahoma/Connexoon box ---
        pin       = self._read_gateway_pin()
        local_ip  = self._read_local_ip()
        port    = self._read_int_parameter("Port", 8443, 1, 65535)
        mode4   = str(self._read_migrated_parameter("ConnectionMode", "Mode4", "LocalIP"))

        if mode4 == "LocalIP":
            # Address holds the IP address in Local IP mode
            if not local_ip:
                Domoticz.Error("Local IP mode: no IP address set in 'Local IP Address' field. Plugin cannot start.")
                return False
            try:
                ipaddress.ip_address(local_ip)
            except ValueError:
                Domoticz.Error(f"Invalid IP address in 'Local IP Address' field: '{local_ip}'. Plugin cannot start.")
                return False
            self.tahoma = SomfyBox(None, port, ip=local_ip)
            self.local       = True
            self.local_ip_mode = True
            Domoticz.Log(f"Local IP connection configured: {local_ip}:{port}")
        elif mode4 == "Local":
            self.tahoma = SomfyBox(pin, port)
            self.local       = True
            self.local_ip_mode = False
            Domoticz.Log(f"Local PIN connection configured on port {port}")
        else:
            self.tahoma = tahoma.Tahoma()
            self.local       = False
            self.local_ip_mode = False
            Domoticz.Log("Web connection configured (via Somfy cloud)")

        # A temporary failure (no internet, Somfy cloud or box unreachable)
        # keeps the plugin enabled and is retried from onHeartbeat. Only a
        # configuration error disables it until the settings are changed.
        self._pin = pin
        self.devices_ready = True
        self.enabled = True
        try:
            done = self._run_setup()
        except Exception as exp:
            self._setup_failed(exp)
            return self.enabled
        if not done:
            self.enabled = False
            self.devices_ready = False
            return False
        return True

    def _run_setup(self):
        """Log in (web mode) and sync the devices. Returns False on a
        configuration error; raises on a temporary error."""
        if not self.local:
            self._ensure_web_login()
        return self.setup_and_sync_devices(self._pin)

    def _setup_failed(self, exp):
        """Schedule a new startup attempt; only the first failure is an error.
        Wrong credentials are not retried (that could get the account blocked)."""
        if isinstance(exp, exceptions.BadCredentials):
            Domoticz.Error(f"Startup failed: {exp}")
            self._setup_pending = False
            self.enabled = False
            self.devices_ready = False
            return
        message = f"Startup failed, retrying in {self._setup_backoff}s: {exp}"
        if self._setup_pending:
            Domoticz.Debug(message)
        else:
            Domoticz.Error(message)
        self._setup_pending = True
        self._setup_retry_at = time.time() + self._setup_backoff
        self._setup_backoff = min(self._setup_backoff * 2, self.RETRY_MAX_SECS)
        self.connected = False
        self._last_error = _short_error(exp)
        try:
            self.create_connection_device()
            self.update_connection_device(False)
        except Exception as e:
            Domoticz.Debug(f"Connection device not updated: {e}")

    def _retry_setup(self):
        """Called from onHeartbeat while a failed startup is pending."""
        if time.time() < self._setup_retry_at:
            return
        try:
            done = self._run_setup()
        except Exception as exp:
            self._setup_failed(exp)
            return
        self._setup_pending = False
        self._setup_backoff = self.RETRY_MIN_SECS
        if not done:
            self.enabled = False
            return
        Domoticz.Status("Startup completed after an earlier failure")
        self.runCounter = 0

    def setup_and_sync_devices(self, pin):
        """Load or create the local token, fetch the devices and create them
        in Domoticz. Returns False on a configuration error that a retry
        cannot fix; raises on a temporary error (no internet, cloud or box
        unreachable)."""
        if not self.local and not self.tahoma.logged_in:
            raise exceptions.LoginFailure("TaHoma not logged in")

        mode_name = "Local IP mode" if self.local_ip_mode else "Local PIN mode"

        # --- TOKEN ---
        if self.local:
            confToken = getConfigItem('token', '0')
            if confToken in (None, "", "0") or self._token_reset_pending():
                if not self._valid_pin(pin):
                    Domoticz.Error(
                        f"{mode_name}: no stored token and no valid Gateway PIN. "
                        "Please enter the Gateway PIN in the Gateway PIN field so a token can be generated."
                    )
                    return False
                Domoticz.Debug("no token found, generating a new one using the PIN")
                self._refresh_local_token(pin)
                Domoticz.Log(f"Token created ({mode_name})")
            else:
                self.tahoma.token = confToken
                Domoticz.Log(f"Token present ({mode_name}), loaded from configuration")

        # --- FETCH DEVICES ---
        fetched = True
        try:
            filtered_devices = self.tahoma.get_devices()
        except exceptions.AuthenticationFailure:
            if not self.local:
                raise
            if not self._valid_pin(pin):
                Domoticz.Error(
                    f"{mode_name}: stored token rejected and no valid Gateway PIN. "
                    "Please enter the Gateway PIN and set Reset token to Yes."
                )
                return False
            Domoticz.Log(f"{mode_name}: stored token rejected (401), creating a new token using the PIN...")
            self._refresh_local_token(pin)
            Domoticz.Log("Token refreshed")
            filtered_devices = self.tahoma.get_devices()
        except exceptions.TahomaException as e:
            # Box unreachable: start anyway, the first good poll syncs the devices
            Domoticz.Error("Failed to get devices: " + str(e))
            filtered_devices = []
            fetched = False

        self.create_devices(filtered_devices)
        self._device_sync_pending = not fetched

        if fetched:
            self._load_gateway_info()

        self.create_connection_device()

        # --- STATUS UPDATEN ---
        self.update_devices_status(utils.filter_states(filtered_devices))

        self.connected = fetched
        self.update_connection_device(fetched)

        return True

    def _load_gateway_info(self):
        """Gateway type and firmware for the connection device (local mode only)."""
        if not self.local:
            return
        try:
            self._gateway_info = utils.parse_gateway_info(self.tahoma.get_gateways())
            if self._gateway_info:
                Domoticz.Log(
                    "Gateway: {type_label} | Status: {connectivity} | "
                    "FW: {protocol_version} | Mode: {mode}".format(**self._gateway_info)
                )
            else:
                Domoticz.Debug("No gateway information returned by the local API")
        except Exception as e:
            Domoticz.Error("Failed to get gateway info: " + str(e))

    def _valid_pin(self, pin):
        return bool(pin and pin != "1234-1234-1234")

    def _reset_token_requested(self):
        return str(self._read_migrated_parameter("ResetToken", "Mode1", "false")).lower() == "true"

    def _token_reset_pending(self):
        """True when 'Reset local API token' is Yes and that reset was not done
        yet. Domoticz keeps the setting on Yes until the user changes it, so
        without this every start and reconnect would add another token to the
        Somfy account. Setting it back to No re-arms the reset."""
        done = str(getConfigItem('token_reset_done', 'false')).lower() == 'true'
        if not self._reset_token_requested():
            if done:
                setConfigItem('token_reset_done', 'false')
            return False
        return not done

    def _ensure_web_login(self):
        if not self.tahoma.logged_in:
            self.tahoma.tahoma_login(
                str(Parameters.get("Username", "")),
                str(Parameters.get("Password", ""))
            )
        return True

    def _refresh_local_token(self, pin):
        if not self._valid_pin(pin):
            raise exceptions.TahomaException("No valid Gateway PIN available for token generation")
        self._ensure_web_login()
        self.tahoma.generate_token(pin)
        activated = self.tahoma.activate_token(pin, self.tahoma.token) or {}
        setConfigItem('token', self.tahoma.token)
        setConfigItem('token_created', datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
        if self._reset_token_requested():
            setConfigItem('token_reset_done', 'true')
            Domoticz.Status(
                "Local API token reset done. Set 'Reset local API token' back to No; "
                "the new token is kept until then."
            )
            self._delete_old_tokens(pin, activated.get("requestId"))
        return self.tahoma.token

    def _delete_old_tokens(self, pin, new_uuid=None):
        """After a token reset: remove the older tokens this plugin created
        (label "Domoticz token") from the Somfy account, keeping the new one.
        Tokens of other apps are never touched. Failures are only logged."""
        try:
            tokens = self.tahoma.get_tokens(pin)
        except Exception as e:
            Domoticz.Debug(f"Could not list local API tokens: {e}")
            return
        ours = [t for t in tokens
                if isinstance(t, dict) and t.get("label") == TOKEN_LABEL and t.get("uuid")]
        if len(ours) < 2:
            return
        if any(t["uuid"] == new_uuid for t in ours):
            keep = new_uuid
        else:
            keep = max(ours, key=lambda t: t.get("gatewayCreationTime") or 0)["uuid"]
        removed = 0
        for t in ours:
            if t["uuid"] == keep:
                continue
            try:
                self.tahoma.delete_token(pin, t["uuid"])
                removed += 1
            except Exception as e:
                Domoticz.Debug(f"Could not delete old token {t['uuid']}: {e}")
        if removed:
            Domoticz.Log(f"Removed {removed} old Domoticz token(s) from the Somfy account")

    def _maybe_reconnect(self):
        """Reconnect after repeated failures, waiting longer after every
        failed attempt. Returns the device list fetched by a successful
        local reconnect (so the caller can use it), otherwise None."""
        if self._login_fail_count < self._max_login_failures:
            return None
        if self._reconnect_stopped or time.time() < self._next_reconnect_at:
            return None
        return self._do_reconnect()

    def _do_reconnect(self):
        Domoticz.Debug("Trying to reconnect/re-login to Tahoma...")
        filtered_devices = None
        try:
            if self.local:
                pin = self._read_gateway_pin()
                confToken = getConfigItem('token', '0')
                if confToken not in (None, "", "0") and not self._token_reset_pending():
                    self.tahoma.token = confToken
                else:
                    self._refresh_local_token(pin)
                    Domoticz.Log("Reconnect created a fresh local API token")
                try:
                    filtered_devices = self.tahoma.get_devices()
                except exceptions.AuthenticationFailure:
                    # The stored token was revoked (e.g. removed in the Somfy
                    # account or after a box reset): create a new one.
                    Domoticz.Log("Stored local API token rejected (401), creating a new one")
                    self._refresh_local_token(pin)
                    filtered_devices = self.tahoma.get_devices()
            else:
                self._ensure_web_login()
        except exceptions.BadCredentials as e:
            Domoticz.Error(f"Reconnect stopped: {e}")
            self._reconnect_stopped = True
            return None
        except Exception as e:
            message = f"Reconnect failed, next attempt in {self._reconnect_backoff}s: {e}"
            if self._reconnect_error_logged:
                Domoticz.Debug(message)
            else:
                Domoticz.Error(message)
                self._reconnect_error_logged = True
            self._next_reconnect_at = time.time() + self._reconnect_backoff
            self._reconnect_backoff = min(self._reconnect_backoff * 2, self.RETRY_MAX_SECS)
            return None

        Domoticz.Log("Reconnect successful.")
        self._login_fail_count = 0
        self._next_reconnect_at = 0.0
        self._reconnect_backoff = self.RETRY_MIN_SECS
        self._reconnect_error_logged = False
        self.connected = True
        self._last_error = ""
        return filtered_devices

    def onStop(self):
        self.enabled = False
        self.devices_ready = False
        Domoticz.Log("Plugin stopped")

    def refresh_daily_data(self):
        """
        Refresh sunrise/sunset daily from Domoticz JSON API.
        - On first call after (re)start: always refresh once.
        - After that: refresh once per day at sun_refresh_time.
        Uses an in-memory date flag to prevent repeated refreshes within the same session.
        """
        now = datetime.datetime.now()
        today = now.date()

        # Determine if a refresh is needed
        first_refresh = self._sun_refreshed_today is None

        if not first_refresh:
            try:
                refresh_hour, refresh_min = map(int, self.sun_refresh_time.split(":"))
                refresh_time_passed = (now.hour, now.minute) >= (refresh_hour, refresh_min)
                daily_refresh_needed = refresh_time_passed and self._sun_refreshed_today < today
            except Exception:
                daily_refresh_needed = False
        else:
            daily_refresh_needed = False

        if not first_refresh and not daily_refresh_needed:
            return

        if self._sun_retry_at is not None and now < self._sun_retry_at:
            return

        try:
            api_url = f"http://{self.domoticz_host}:{self.domoticz_port}/json.htm?type=command&param=getSunRiseSet"
            with urllib.request.urlopen(api_url, timeout=10) as response:
                data = json.loads(response.read().decode('utf-8'))
                self.last_sunrise = data.get("Sunrise", "06:00:00")[:5]
                self.last_sunset  = data.get("Sunset", "22:00:00")[:5]

            self._sun_retry_at = None
            self._sun_error_logged = False
            Domoticz.Log(
                f"Sunrise/sunset refreshed @ {now.strftime('%H:%M')}: "
                f"sunrise={self.last_sunrise} sunset={self.last_sunset} | "
                + self._day_night_times_str()
            )

        except Exception as e:
            # E.g. the Domoticz web server is not up yet right after a restart.
            # Keep the previous (or default) times and try again in 5 minutes
            # instead of using the defaults for the rest of the day.
            if not self._sun_error_logged:
                Domoticz.Error(f"Sunrise/sunset couldn't be loaded, retrying every 5 minutes: {e}")
                self._sun_error_logged = True
            else:
                Domoticz.Debug(f"Sunrise/sunset still couldn't be loaded: {e}")
            if not self.last_sunrise:
                self.last_sunrise = "06:00"
            if not self.last_sunset:
                self.last_sunset = "22:00"
            self._sun_retry_at = now + datetime.timedelta(minutes=5)
            return

        self._sun_refreshed_today = today

    def _day_night_times_str(self):
        """Returns a formatted string with day/night start times based on sunrise/sunset + delays."""
        if not self.last_sunrise or not self.last_sunset:
            return ""

        sr_hour, sr_min = map(int, self.last_sunrise.split(':'))
        ss_hour, ss_min = map(int, self.last_sunset.split(':'))

        day_start_min   = sr_hour * 60 + sr_min - self.sunriseDelay
        night_start_min = ss_hour * 60 + ss_min + self.sunsetDelay

        day_str   = f"{day_start_min // 60:02d}:{day_start_min % 60:02d}"
        night_str = f"{night_start_min // 60:02d}:{night_start_min % 60:02d}"

        return f"Day starts {day_str} | Night starts {night_str}"

    def onCommand(self, DeviceId, Unit, Command, Level, Hue):
        Domoticz.Debug(f"onCommand: DeviceId: {DeviceId}, Unit: {Unit}, Command: {Command}, Level: {Level}, Hue: {Hue}")
        return self._dispatch_command(DeviceId, Unit, Command, Level, Hue, first_seen=None)

    def _flush_pending_commands(self):
        """Retry any commands that arrived before Devices was ready. Called every
        onHeartbeat tick; a no-op when nothing is queued."""
        if not self._pending_commands:
            return

        pending, self._pending_commands = self._pending_commands, []
        for DeviceId, Unit, Command, Level, Hue, first_seen in pending:
            self._dispatch_command(DeviceId, Unit, Command, Level, Hue, first_seen=first_seen)

    def _queue_command_for_retry(self, DeviceId, Unit, Command, Level, Hue, first_seen, not_ready_reason):
        """Queue a command for retry (up to PENDING_COMMAND_MAX_AGE_SECS) instead
        of dropping it - `first_seen` is None for a fresh command from Domoticz,
        or the original queue timestamp when called from _flush_pending_commands."""
        now = time.time()
        queued_since = first_seen if first_seen is not None else now
        if now - queued_since > self.PENDING_COMMAND_MAX_AGE_SECS:
            Domoticz.Error(
                f"Giving up on command for DeviceId {DeviceId}/Unit {Unit}: "
                f"{not_ready_reason} after {int(now - queued_since)}s."
            )
            return
        self._pending_commands.append((DeviceId, Unit, Command, Level, Hue, queued_since))
        if first_seen is None:
            Domoticz.Status(
                f"{not_ready_reason}; command for DeviceId {DeviceId}/Unit {Unit} queued for retry."
            )

    def _dispatch_command(self, DeviceId, Unit, Command, Level, Hue, first_seen):
        """Resolve DeviceId/Unit and execute the command. If Devices isn't ready
        yet, queue it for retry instead of dropping it."""
        if not self.devices_ready:
            # Domoticz can replay a queued/scene command immediately when the
            # plugin process starts, before onStart() has run at all. Checking
            # our dedicated readiness flag here - instead of touching Devices[...]
            # straight away - avoids Domoticz's own C++ layer logging a
            # "Devices dictionary null or not valid in 'FindDevice'" error for
            # every such attempt (that message is logged by Domoticz itself,
            # before our except clause below even runs, and can't be
            # suppressed from here).
            self._queue_command_for_retry(
                DeviceId, Unit, Command, Level, Hue, first_seen,
                "Plugin still starting up"
            )
            return False

        if self._setup_pending:
            Domoticz.Error(
                f"Command for DeviceId {DeviceId}/Unit {Unit} ignored: no connection to the box yet "
                f"({self._last_error or 'startup pending'})"
            )
            return False

        try:
            device_name = Devices[DeviceId].Units[Unit].Name
        except KeyError:
            Domoticz.Error(f"Unknown DeviceId/Unit {DeviceId}/{Unit} in onCommand, ignoring command.")
            return False

        if not DeviceId.startswith(("io://", "rts://")):
            # e.g. the hidden "Pod" device that older versions created
            Domoticz.Error(f"Device {device_name} cannot be controlled, ignoring command.")
            return False

        commands = {}
        params = []

        if Unit == 1 and DeviceId in self._light_devices:
            if Command == "On":
                commands["name"] = "on"
            elif Command == "Off":
                commands["name"] = "off"
            else:
                Domoticz.Error(f"Command {Command} not supported for light")
                return False
        elif Unit == 1 and DeviceId in self._cycle_devices:
            # Sequential (4T) drives only know "cycle": each pulse steps
            # open -> stop -> close -> stop. Any press of the button (or of an
            # older Door Lock device created for it) sends one pulse.
            if Command in ("On", "Off", "Open", "Close", "Stop"):
                commands["name"] = "cycle"
            else:
                Domoticz.Error(f"Command {Command} not supported for cycle device")
                return False
        elif Unit == 1:
            if Command in ("Off", "Close"):
                commands["name"] = "close"
            elif Command in ("On", "Open"):
                commands["name"] = "open"
            elif Command == "Stop":
                commands["name"] = "stop"
            elif "Set Level" in Command:
                commands["name"] = "setClosure"
                # Reverted to the pre-5.3.6 behavior at the user's request:
                # always invert on send, Awning included. The device-class-
                # aware mapping (matching update_devices_status()'s read-side
                # Awning special case) technically closed the loop for #100,
                # but didn't match this Awning hardware's actual behavior in
                # practice - the always-invert convention below is what the
                # user wants back.
                tmp = max(100 - int(Level), 0)
                params.append(tmp)
                commands["parameters"] = params
            else:
                Domoticz.Error(f"Command {Command} not supported for unit 1")
                return False
        elif Unit == 2:
            if "Set Level" in Command:
                commands["name"] = "setOrientation"
                # update_devices_status() reads core:SlateOrientationState
                # verbatim (no inversion) for all device classes, so the
                # value sent here must match, not be inverted.
                tmp = max(int(Level), 1)
                params.append(tmp)
                commands["parameters"] = params
            else:
                Domoticz.Error(f"Command {Command} not supported for unit 2")
                return False
        elif Unit == 3:
            if "On" in Command:
                commands["name"] = "my"
            else:
                Domoticz.Error(f"Command {Command} not supported for unit 3")
                return False
        elif Unit == 4:
            # "Discreet"/lowspeed unit: only created for devices whose gateway
            # definition lists setPositionAndLinearSpeed (see create_devices()).
            if Command in ("Off", "Close"):
                commands["name"] = "setPositionAndLinearSpeed"
                params.extend([100, "lowspeed"])
                commands["parameters"] = params
            elif Command in ("On", "Open"):
                commands["name"] = "setPositionAndLinearSpeed"
                params.extend([0, "lowspeed"])
                commands["parameters"] = params
            elif str(Command).strip().lower() == "stop":
                commands["name"] = "stop"
            elif "Set Level" in Command:
                commands["name"] = "setPositionAndLinearSpeed"
                tmp = max(100 - int(Level), 0)
                params.extend([tmp, "lowspeed"])
                commands["parameters"] = params
            else:
                Domoticz.Error(f"Command {Command!r} (Level={Level!r}) not supported for unit 4")
                return False
        elif Unit == 5:
            # Ventilation unit: only created for devices that report a
            # "partial" alias in core:SupportedAliases (see create_devices()).
            if "On" in Command and DeviceId in self._ventilation_aliases:
                commands["name"] = "goToAlias"
                params.append(self._ventilation_aliases[DeviceId])
                commands["parameters"] = params
            else:
                Domoticz.Error(f"Command {Command} not supported for unit 5")
                return False
        else:
            Domoticz.Error(f"Unit {Unit} not supported")
            return False

        data = {
            "label": f"Domoticz - {device_name} - {commands['name']}",
            "actions": [{"deviceURL": DeviceId, "commands": [commands]}]
        }
        # The local API takes the dict as JSON body, the web API a JSON string
        command_data = data if self.local else json.dumps(data, indent=None, sort_keys=True)

        if not self.local and not self.tahoma.logged_in:
            Domoticz.Log("Not logged in, trying to login")
            try:
                self._ensure_web_login()
            except Exception as e:
                self._login_fail_count += 1
                Domoticz.Error(f"Login failed, aborting command: {e}")
                self._maybe_reconnect()
                return False
            self._login_fail_count = 0

        # Send command
        try:
            try:
                self.tahoma.send_command(command_data)
            except exceptions.AuthenticationFailure:
                # Local mode: the stored token was revoked. Reconnect (which
                # creates a new token) and retry once instead of waiting for
                # three failed polls.
                if not self.local or self._reconnect_stopped:
                    raise
                Domoticz.Log("Local API token rejected, reconnecting and retrying command")
                self.connected = False
                self._do_reconnect()  # sets connected back to True on success
                if not self.connected:
                    raise
                self.tahoma.send_command(command_data)
            except exceptions.TahomaException:
                # Web mode: the cloud session can expire before our own expiry
                # time; send_command() then marks us logged out. Log in again
                # and retry once instead of dropping the command.
                if self.local or self.tahoma.logged_in:
                    raise
                Domoticz.Log("Web session expired, logging in again and retrying command")
                self._ensure_web_login()
                self.tahoma.send_command(command_data)
            self.temp_interval_end = time.time() + self.temp_time
            self.runCounter = 0
        except Exception as exp:
            Domoticz.Error(f"Failed to send command: {exp}")
            return False

        return True

    def onHeartbeat(self):
        self.runCounter -= 1

        if not self.enabled:
            return False

        if self._setup_pending:
            self._retry_setup()
            if self._setup_pending or not self.enabled:
                return True

        self._flush_pending_commands()

        today = datetime.datetime.now().day
        if today != self.last_config_day:
            Domoticz.Log("New day detected, config.txt reloaded")
            self.load_config_txt(log=True)
            self.last_config_day = today

        self.refresh_daily_data()

        if self._last_logged_sunrise is None:
            self._last_logged_sunrise = self.last_sunrise
        if self._last_logged_sunset is None:
            self._last_logged_sunset = self.last_sunset

        now = datetime.datetime.now()
        now_minutes = now.hour * 60 + now.minute

        sunrise_str = self.last_sunrise or "06:00"
        sunset_str = self.last_sunset or "22:00"

        sr_hour, sr_min = map(int, sunrise_str.split(":"))
        ss_hour, ss_min = map(int, sunset_str.split(":"))

        sunrise_minutes = sr_hour * 60 + sr_min
        sunset_minutes = ss_hour * 60 + ss_min

        if sunrise_minutes - self.sunriseDelay <= now_minutes < sunset_minutes + self.sunsetDelay:
            standard_interval = self.dayInterval
            status_label = "DAY-MODE"
        else:
            standard_interval = self.nightInterval
            status_label = "NIGHT-MODE"

        if self._last_mode != status_label:
            Domoticz.Status(
                f"Mode switched to {status_label}. Polling interval is now {standard_interval}s"
            )
            self._last_mode = status_label

        if self.last_interval is None:
            self.last_interval = standard_interval

        self.log_changes(
            standard_interval,
            self.last_sunrise,
            self.last_sunset,
            status_label
        )

        #
        # Fast polling after command
        #
        if time.time() < self.temp_interval_end:
            interval = self.temp_delay

            if not self._temp_log_active:
                remaining = math.ceil(self.temp_interval_end - time.time())
                Domoticz.Status(
                    f"Action detected! Fast polling ({self.temp_delay}s) active for {remaining}s"
                )
                self._temp_log_active = True
        else:
            interval = standard_interval

            if self._temp_log_active:
                Domoticz.Status(
                    f"Fast polling ended. Returning to standard interval ({interval}s)"
                )
                self._temp_log_active = False

        #
        # Polling cycle
        #
        if self.runCounter <= 0:
            # Keep all DomoticzEx/plugin activity on the Domoticz callback
            # thread. Native Python worker threads can be routed through the
            # wrong plugin interpreter on older Domoticz/Python 3.11 builds,
            # resulting in a null/invalid Devices dictionary in FindDevice.
            try:
                if not self.local:
                    self._ensure_web_login()
                filtered_devices = self.tahoma.get_devices()
            except Exception as e:
                short = _short_error(e)
                if self.connected is not False:
                    Domoticz.Error(f"Communication lost: {short}")
                self.connected = False
                self._last_error = short
                self.update_connection_device(False)

                self._login_fail_count += 1
                filtered_devices = self._maybe_reconnect()

            if filtered_devices is not None:
                try:
                    self._apply_poll(filtered_devices)
                except Exception as e:
                    Domoticz.Error(f"Processing the device list failed: {e!r}")

            self.runCounter = interval

        return True

    def _apply_poll(self, filtered_devices):
        """Process a device list from a successful poll or reconnect."""
        if self.connected is False:
            Domoticz.Log("Connection restored")
        self.connected = True
        self._last_error = ""
        self._login_fail_count = 0

        if self._device_sync_pending:
            # The box was unreachable at startup: register lights,
            # temperature sensors and ventilation aliases (and create
            # any missing devices) now that the list is available.
            Domoticz.Log("Device list received, syncing devices")
            self.create_devices(filtered_devices)
            self._load_gateway_info()
            self._device_sync_pending = False
        else:
            # Devices added to the box while the plugin runs. A device the
            # user deleted in Domoticz was known already, so it is not
            # created again until the next restart.
            new_devices = [d for d in filtered_devices if d.get("deviceURL") not in self._known_urls]
            if new_devices:
                Domoticz.Log("New device(s) on the box: " + ", ".join(d.get("label", "?") for d in new_devices))
                self.create_devices(new_devices)

        self.update_devices_status(utils.filter_states(filtered_devices))
        self.update_connection_device(True)


    def update_devices_status(self, Updated_devices):
        Domoticz.Debug("updating device status on num datasets: "+str(len(Updated_devices)))
        Domoticz.Debug("updating device status on data: "+str(Updated_devices))
        for dataset in Updated_devices:
            try:
                self._update_device_status(dataset)
            except Exception as e:
                # One unexpected state (e.g. a unit that does not exist for
                # this device) must not stop the other devices from updating,
                # nor be treated as a lost connection by onHeartbeat.
                Domoticz.Error("Status update failed for {}: {!r}".format(dataset.get("deviceURL"), e))

    def _update_device_status(self, dataset):
        """Apply the states of one device."""
        Domoticz.Debug("checking dataset: "+str(dataset))

        if dataset["deviceURL"] not in Devices:
            # Usually a device deleted in Domoticz: report it once, not every poll.
            # It is created again when the plugin restarts.
            if dataset["deviceURL"] not in self._missing_devices:
                self._missing_devices.add(dataset["deviceURL"])
                Domoticz.Log("Device {} not found in Domoticz (deleted?), ignoring its updates "
                             "until the plugin restarts".format(dataset["deviceURL"]))
            return

        if dataset["deviceURL"].startswith("io://"):
            dev = dataset["deviceURL"]
            deviceClassTrig = dataset.get("deviceClass")
            states = dataset["deviceStates"]
            lumstatus_l = False
            lumlevel = 0
            battery = {}

            # A partially-open device reports OpenClosedState "open" next to
            # its real position; the binary state must not overwrite it (an
            # awning stopped at 25% would otherwise jump to 100%).
            has_position = any(
                s.get("name") in ("core:ClosureState", "core:DeploymentState")
                for s in states
            )

            for state in states:
                level = None
                status_num = 0

                if state["name"] in ("core:ClosureState", "core:DeploymentState"):
                    raw_level = max(0, min(int(state["value"]), 100))
                    if deviceClassTrig == "Awning":
                        level = raw_level
                    else:
                        level = 100 - raw_level
                    status_num = 1

                elif state["name"] == "core:SlateOrientationState":
                    level = int(state["value"])
                    status_num = 2

                elif state["name"] == "core:LuminanceState":
                    lumlevel = state["value"]
                    lumstatus_l = True

                elif state["name"] == "core:OnOffState" and dev in self._light_devices:
                    if state["value"] == "on":
                        UpdateDevice(dev, 1, 1, "On")
                    elif state["value"] == "off":
                        UpdateDevice(dev, 1, 0, "Off")

                elif state["name"] == "core:TemperatureState" and dev in self._temperature_devices:
                    try:
                        temperature = round(float(state["value"]), 1)
                    except (ValueError, TypeError):
                        Domoticz.Error(
                            "Invalid temperature value for {}: {}".format(dev, state["value"])
                        )
                        continue
                    UpdateDevice(dev, 1, 0, str(temperature))

                elif state["name"] == "core:RSSILevelState":
                    UpdateSignalLevel(dev, state["value"])

                elif state["name"] == "core:StatusState":
                    UpdateTimedOut(dev, state["value"])

                elif state["name"] in utils.BATTERY_STATES:
                    battery[state["name"]] = state["value"]

                elif state["name"] in (
                    "core:OpenClosedState",
                    "core:OpenClosedPedestrianState",
                    "core:OpenClosedPartialState",
                ) and not has_position:
                    if state["value"] == "closed":
                        level = 0
                    elif state["value"] == "open":
                        level = 100
                    status_num = 1

                Domoticz.Debug("checking for update on state[name]: '" + state["name"] + "' with status_num = '" + str(status_num) + "' for device: '" + dev + "'")

                if status_num > 0 and level is not None and status_num not in Devices[dev].Units:
                    # e.g. a slat orientation from a device that only has unit 1,
                    # or a unit the user deleted in Domoticz
                    Domoticz.Debug("No unit {} for {}, skipping {}".format(status_num, dev, state["name"]))
                elif status_num > 0 and level is not None:
                    if Devices[dev].Units[status_num].sValue:
                        try:
                            int_level = int(Devices[dev].Units[status_num].sValue)
                        except (ValueError, TypeError):
                            int_level = 0
                    else:
                        int_level = 0
                    if level != int_level:
                        Domoticz.Status("Updating device : " + Devices[dev].Units[status_num].Name)
                        if level == 0:
                            nValue = 0
                            sValue = "0"
                        elif level == 100:
                            nValue = 1
                            sValue = "100"
                        else:
                            nValue = 2
                            sValue = str(level)
                        UpdateDevice(dev, status_num, nValue, sValue)

                        # Mirror the same position to unit 4 (the "discreet"/
                        # lowspeed slider), since the gateway only reports a
                        # single closure state and this loop would otherwise
                        # only ever write it to unit 1.
                        if status_num == 1 and 4 in Devices[dev].Units:
                            UpdateDevice(dev, 4, nValue, sValue)

            if battery:
                # Several battery states can arrive together: the percentage wins
                for name in utils.BATTERY_STATES:
                    if name in battery and utils.battery_to_level(battery[name]) is not None:
                        UpdateBatteryLevel(dev, battery[name])
                        break

            if lumstatus_l:
                try:
                    int_lumlevel = float(Devices[dev].Units[1].sValue or 0)
                except (ValueError, TypeError):
                    int_lumlevel = 0
                try:
                    new_lumlevel = float(lumlevel)
                except (ValueError, TypeError):
                    Domoticz.Error(
                        "Invalid luminance value for {}: {}".format(dev, lumlevel)
                    )
                    return
                if new_lumlevel != int_lumlevel and new_lumlevel != 120000:
                    Domoticz.Status("Updating device : " + Devices[dev].Units[1].Name)
                    UpdateDevice(dev, 1, 3, str(lumlevel))

    def create_devices(self, filtered_devices):
        Domoticz.Debug("create_devices: devices found, domoticz: "+str(len(Devices))+" API: "+str(len(filtered_devices)))
        for device in filtered_devices:
            Domoticz.Debug("create_devices: check if need to create device: "+device["label"])

            url = device["deviceURL"]
            self._known_urls.add(url)
            label = device["label"]
            ui_class = device["definition"]["uiClass"]
            Domoticz.Debug("Device '{}' uiClass={} commands={} aliases={}".format(
                label, ui_class,
                [command.get("commandName") for command in device["definition"].get("commands", [])],
                [a.get("value") for a in device.get("attributes", []) if a.get("name") == "core:SupportedAliases"]
            ))

            deviceType = 244
            swtype = 13
            subtype2 = 73
            used = 1
            if utils.is_temperature_device(device):
                # Temperature sensor (e.g. built into an Amy 1 io remote)
                self._temperature_devices.add(url)
                deviceType = 80
                subtype2 = 5
                swtype = 0
            elif ui_class == "Light" and url.startswith("io://"):
                # Light integrated in a garage door drive (e.g. Moto io): On/Off switch
                self._light_devices.add(url)
                swtype = 0
            elif utils.is_cycle_device(device):
                # Sequential drive that only accepts "cycle" (e.g. RTS garage
                # door module rts:GarageDoor4TRTSComponent): push button
                self._cycle_devices.add(url)
                swtype = 9
            elif ui_class in ("GarageDoor", "Gate"):
                # Garage Door and Gate are created as Inverted Door Lock
                swtype = 20
            elif ui_class == "RollerShutter":
                swtype = 21
            elif ui_class == "LightSensor":
                deviceType = 246
                swtype = 12
                subtype2 = 1

            # unit number -> Domoticz.Unit kwargs; only units not yet present get created
            wanted_units = {}
            if ui_class in ("VenetianBlind", "ExteriorVenetianBlind"):
                wanted_units[1] = dict(Name=label + " up/down", Type=deviceType, Subtype=subtype2, Switchtype=swtype, Used=used)
                wanted_units[2] = dict(Name=label + " orientation", Type=244, Subtype=73, Switchtype=swtype, Used=used)
            else:
                wanted_units[1] = dict(Name=label, Type=deviceType, Subtype=subtype2, Switchtype=swtype, Used=used)
            if self._create_my_devices() and self._device_supports_command(device, "my"):
                wanted_units[3] = dict(Name=label + " my", Type=244, Subtype=73, Switchtype=9, Used=True)
            if self._device_supports_command(device, "setPositionAndLinearSpeed"):
                wanted_units[4] = dict(Name=label + " discreet", Type=244, Subtype=73, Switchtype=21, Used=True)
            ventilation_alias = utils.partial_alias(device)
            if ventilation_alias is not None and self._device_supports_command(device, "goToAlias"):
                # Ventilation ("partial") position of garage doors (e.g. Moto io), as push button
                self._ventilation_aliases[url] = ventilation_alias
                wanted_units[5] = dict(Name=label + " ventilation", Type=244, Subtype=73, Switchtype=9, Used=True)

            is_new = url not in Devices
            if is_new:
                Domoticz.Debug("create_devices: Must create new device: " + label)
                Domoticz.Device(DeviceID=url)
                existing_units = {}
            else:
                existing_units = Devices[url].Units

            for unit_nr, kwargs in wanted_units.items():
                if unit_nr in existing_units:
                    continue
                Domoticz.Unit(Unit=unit_nr, DeviceID=url, **kwargs).Create()
                if not is_new:
                    Domoticz.Log("Added missing unit %d (%s) for existing device: %s" % (unit_nr, kwargs["Name"], label))

            if is_new:
                Domoticz.Log("New device created: " + label)

        Domoticz.Debug("create_devices: finished create devices")

    def _create_my_devices(self):
        return str(Parameters.get("CreateMyDevice", "false")).lower() == "true"

    def _device_supports_command(self, device, command_name):
        return any(command["commandName"] == command_name for command in device["definition"]["commands"])

    def create_connection_device(self):
        if _CONNECTION_DEVICE_ID not in Devices:
            Domoticz.Device(DeviceID=_CONNECTION_DEVICE_ID)
            Domoticz.Unit(
                Name="Somfy Connection Status",
                Unit=1,
                Type=243,
                Subtype=22,
                DeviceID=_CONNECTION_DEVICE_ID,
                Used=1
            ).Create()
            Domoticz.Log("Connection indicator device created")

    def update_connection_device(self, connected):
        if _CONNECTION_DEVICE_ID not in Devices:
            return
        if self.local_ip_mode:
            conn_type = "Local IP"
        elif self.local:
            conn_type = "Local PIN"
        else:
            conn_type = "Web"
        if connected:
            nValue = 1
            gw = self._gateway_info
            type_label = gw.get("type_label", "")
            protocol = gw.get("protocol_version", "")
            status = gw.get("connectivity", "")
            line1 = f"Connect - {conn_type} API | {type_label}" if type_label else f"Connect - {conn_type} API"
            line2 = f"FW : {protocol} | Status: {status}" if protocol or status else ""
            if self.local:
                token_created = getConfigItem('token_created', '')
                line3 = f"Token created: {token_created}" if token_created else "Token: present"
            else:
                line3 = ""
            parts = [p for p in [line1, line2, line3] if p]
            sValue = "\n".join(parts)
        else:
            error = self._last_error if self._last_error else "unknown"
            nValue = 4
            sValue = f"Disconnected | Error: {error}"
        unit = Devices[_CONNECTION_DEVICE_ID].Units[1]
        if unit.nValue != nValue or unit.sValue != sValue:
            unit.nValue = nValue
            unit.sValue = sValue
            unit.Update()
            Domoticz.Debug(f"Connection device updated: {sValue}")

    def load_config_txt(self, log=False):
        config_path = os.path.join(os.path.dirname(__file__), "config.txt")
        if not os.path.exists(config_path):
            if log:
                Domoticz.Log("No config.txt found, using the default settings "
                             "(copy config.txt.example to config.txt to change them)")
            return

        try:
            with open(config_path, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue

                    key, value = line.split("=", 1)
                    key = key.strip().upper()
                    val = value.strip()

                    if key == "DOMOTICZ_HOST":
                        self.domoticz_host = val
                    elif key == "DOMOTICZ_PORT":
                        self.domoticz_port = str(
                            self._read_config_int(key, val, 8080, 1, 65535)
                        )
                    elif key == "DAY_INTERVAL":
                        self.dayInterval = self._read_config_int(key, val, 30, 1)
                    elif key == "NIGHT_INTERVAL":
                        self.nightInterval = self._read_config_int(key, val, 900, 1)
                    elif key == "TEMP_DELAY":
                        self.temp_delay = self._read_config_int(key, val, 10, 0)
                    elif key == "TEMP_TIME":
                        self.temp_time = self._read_config_int(key, val, 60, 1)
                    elif key == "SUN_REFRESH_TIME":
                        self.sun_refresh_time = val  # expected format "HH:MM"
                    elif key == "SUNRISE_DELAY":
                        self.sunriseDelay = self._read_config_int(key, val, 30)
                    elif key == "SUNSET_DELAY":
                        self.sunsetDelay = self._read_config_int(key, val, 60)

            if log:
                Domoticz.Log("Config.txt loaded.")
        except Exception as e:
            Domoticz.Error(f"Error in load_config_txt: {str(e)}")

    def log_changes(self, interval, sunrise_str, sunset_str, status_label):
        """Logs changes in interval, sunrise, and sunset, only if they differ from last known values."""
        sunrise_changed  = self._last_logged_sunrise != sunrise_str
        sunset_changed   = self._last_logged_sunset  != sunset_str
        interval_changed = self.last_interval != interval

        if interval_changed:
            Domoticz.Log(f"Polling interval changed to {interval}s")

        if sunrise_changed or sunset_changed:
            Domoticz.Log(
                f"Sun times changed: sunrise {self._last_logged_sunrise} -> {sunrise_str} | "
                f"sunset {self._last_logged_sunset} -> {sunset_str}"
            )

        self.last_interval        = interval
        self._last_logged_sunrise = sunrise_str
        self._last_logged_sunset  = sunset_str


_plugin = BasePlugin()

# Domoticz only calls the callbacks that exist; this plugin opens no
# Domoticz.Connection, so onConnect/onMessage/onDisconnect are not needed.

def onStart():
    _plugin.onStart()

def onStop():
    _plugin.onStop()

def onCommand(DeviceId, Unit, Command, Level, Hue):
    _plugin.onCommand(DeviceId, Unit, Command, Level, Hue)

def onHeartbeat():
    _plugin.onHeartbeat()

# Generic helper functions

def _short_error(exp):
    """Short, readable reason for the connection device and the log."""
    msg = str(exp).lower()
    if "no route to host" in msg:
        return "No route to host"
    if "connection refused" in msg:
        return "Connection refused"
    if "timed out" in msg:
        return "Connection timed out"
    return str(exp)

def DumpConfigToLog():
    Domoticz.Debug("Parameters count: " + str(len(Parameters)))
    for x in Parameters:
        if Parameters[x] != "":
            Domoticz.Debug("Parameter: '" + x + "':'" + str(_mask_secret(x, Parameters[x])) + "'")
    Configurations = Domoticz.Configuration()
    Domoticz.Debug("Configuration count: " + str(len(Configurations)))
    for x in Configurations:
        if Configurations[x] != "":
            Domoticz.Debug("Configuration '" + x + "':'" + str(_mask_secret(x, Configurations[x])) + "'")
    Domoticz.Debug("Device count: " + str(len(Devices)))
    for x in Devices:
        Domoticz.Debug("Device:           " + str(x) + " - " + str(Devices[x]))
    return

#############
# Configuration Helpers
#############

def _mask_secret(Key, Value):
    key = str(Key).lower()
    if key == "gateway" or any(
        secret in key for secret in ("password", "token", "cookie", "authorization", "pin", "username")
    ):
        return "***"
    return Value

def getConfigItem(Key=None, Default=None):
    Value = Default
    try:
        Config = Domoticz.Configuration()
        if Key is not None:
            Value = Config[Key]
        else:
            Value = Config
    except KeyError:
        Value = Default
    except Exception as inst:
        Domoticz.Error("Domoticz.Configuration read failed: '"+str(inst)+"'")
    return Value

def setConfigItem(Key=None, Value=None):
    Config = {}
    if type(Value) not in (str, int, float, bool, bytes, bytearray, list, dict):
        Domoticz.Error("A value is specified of a not allowed type: '" + str(type(Value)) + "'")
        return Config
    try:
        Config = Domoticz.Configuration()
        if Key is not None:
            Config[Key] = Value
        else:
            Config = Value
        Config = Domoticz.Configuration(Config)
    except Exception as inst:
        Domoticz.Error("Domoticz.Configuration operation failed: '"+str(inst)+"'")
    return Config

def UpdateSignalLevel(Device, rssi):
    """Show the io signal strength (core:RSSILevelState) on every unit of the
    device: as SignalLevel (0-10, Domoticz shows 12+ as "-") and as the real
    value in a "Signal: NN%" line of the description. Only writes on change."""
    level = utils.rssi_to_signal_level(rssi)
    if level is None or Device not in Devices:
        return
    for unit in Devices[Device].Units.values():
        description = utils.description_with_signal(unit.Description, rssi)
        description_changed = description != (unit.Description or "")
        if description_changed:
            # UpdateProperties writes every property; reload first so a name or
            # description edited in the Domoticz UI is not overwritten
            unit.Refresh()
            description = utils.description_with_signal(unit.Description, rssi)
            description_changed = description != (unit.Description or "")
        if unit.SignalLevel == level and not description_changed:
            continue
        unit.SignalLevel = level
        unit.Description = description
        try:
            unit.Update(UpdateProperties=description_changed)
            Domoticz.Debug("Signal level {} -> {} ({})".format(rssi, level, unit.Name))
        except Exception as e:
            Domoticz.Log("Signal level update failed: " + unit.Name + " - " + str(e))


def UpdateBatteryLevel(Device, value):
    """Show the battery state of a battery-powered io device as BatteryLevel
    (0-100) on every unit of the device. Only writes on change."""
    level = utils.battery_to_level(value)
    if level is None or Device not in Devices:
        return
    for unit in Devices[Device].Units.values():
        if unit.BatteryLevel == level:
            continue
        unit.BatteryLevel = level
        try:
            unit.Update()
            Domoticz.Debug("Battery level {} -> {} ({})".format(value, level, unit.Name))
        except Exception as e:
            Domoticz.Log("Battery level update failed: " + unit.Name + " - " + str(e))


def UpdateTimedOut(Device, status):
    """Mark the device as timed out (red in Domoticz) while the box reports it
    unavailable (core:StatusState / DeviceUnavailableEvent)."""
    if Device not in Devices or status not in ("available", "unavailable"):
        return
    timed_out = 1 if status == "unavailable" else 0
    # Domoticz does not store TimedOut in its database: it reads this
    # attribute from the plugin. After a restart it starts at 0 and the
    # first poll (core:StatusState) sets it again.
    if Devices[Device].TimedOut != timed_out:
        Devices[Device].TimedOut = timed_out
        name = next(iter(Devices[Device].Units.values())).Name if Devices[Device].Units else Device
        if timed_out:
            Domoticz.Error("Device unavailable: " + name)
        else:
            Domoticz.Status("Device available again: " + name)


def UpdateDevice(Device, Unit, nValue, sValue, AlwaysUpdate=False):
    if Device not in Devices or Unit not in Devices[Device].Units:
        # e.g. a unit the user deleted in Domoticz
        Domoticz.Debug("UpdateDevice: no unit {} for {}, skipped".format(Unit, Device))
        return
    Domoticz.Debug("Updating device " + Devices[Device].Units[Unit].Name +
                  " with current sValue '" + Devices[Device].Units[Unit].sValue +
                  "' to '" + sValue + "'")
    if AlwaysUpdate or (Devices[Device].Units[Unit].nValue != nValue) or (Devices[Device].Units[Unit].sValue != sValue):
        try:
            Devices[Device].Units[Unit].nValue = nValue
            Devices[Device].Units[Unit].sValue = sValue
            try:
                Devices[Device].Units[Unit].LastLevel = int(sValue)
            except (ValueError, TypeError):
                pass  # sValue is not numeric (e.g. "open"/"closed"), skip LastLevel
            Devices[Device].Units[Unit].Update()
            Domoticz.Debug("Update " + str(nValue) + ":'" + str(sValue) + "' (" + Devices[Device].Units[Unit].Name + ")")
        except Exception as e:
            Domoticz.Log("Update of device failed: " + str(Unit) + " - " + str(e))
    return
