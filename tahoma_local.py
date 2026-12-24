import requests
import exceptions
import datetime
import utils
import DomoticzEx as Domoticz

import warnings
import urllib3
from contextlib import contextmanager


@contextmanager
def _suppress_insecure_warning():
    """Locally suppress urllib3's InsecureRequestWarning for requests to the
    local Somfy/TaHoma hub, which uses a self-signed certificate by design
    (verify=False). Scoped to this context only, instead of disabling the
    warning process-wide for the whole interpreter."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=urllib3.exceptions.InsecureRequestWarning)
        yield


class TahomaWebApi:
    base_url_web = "https://ha101-1.overkiz.com"
    headers_url = {"Content-Type": "application/x-www-form-urlencoded"}
    headers_json = {"Content-Type": "application/json"}
    headers_with_token = {"Content-Type": "application/json"}
    login_url = "/enduser-mobile-web/enduserAPI/login"
    timeout = utils.REQUEST_TIMEOUT
    __expiry_date = datetime.datetime.now()
    logged_in_expiry_days = 6
    cookie = None
    __token = None
    __logged_in = False

    @property
    def logged_in(self):
        utils.debug("checking logged in status: self.__logged_in = "+str(self.__logged_in)+" and self.__expiry_date >= datetime.datetime.now() = " + str(self.__expiry_date >= datetime.datetime.now()))
        if self.__logged_in and (self.__expiry_date >= datetime.datetime.now()):
            return True
        else:
            return False

    def tahoma_login(self, username, password):
        data = {"userId": username, "userPassword": password}
        try:
            response = requests.post(self.base_url_web + self.login_url, headers=self.headers_url, data=data, timeout=self.timeout)
        except requests.exceptions.RequestException as exp:
            utils.debug("Login request failed: " + str(exp))
            raise exceptions.LoginFailure("Network error during login: " + str(exp)) from exp

        Data = utils.response_json(response, "login")
        utils.debug("Login response: status_code: '"+str(response.status_code)+"' response body: '"+str(Data)+"'")

        if response.status_code == 200:
            self.__logged_in = True
            self.__expiry_date = datetime.datetime.now() + datetime.timedelta(days=self.logged_in_expiry_days)
            utils.debug("Tahoma authentication succeeded, login valid until " + self.__expiry_date.strftime("%Y-%m-%d %H:%M:%S"))
            self.cookie = response.cookies
            utils.debug(
                "login: cookie present = %s, headers = %s",
                bool(response.cookies),
                utils.masked_headers(response.headers),
            )

        elif ((response.status_code == 401) or (response.status_code == 400)):
            strData = str(Data.get("error", "")) if isinstance(Data, dict) else ""
            self.__logged_in = False
            self.cookie = None

            if ("Too many" in strData):
                utils.debug("Too many connections, must wait")
                raise exceptions.LoginFailure("Too many connections, must wait")
            elif ("Bad credentials" in strData):
                utils.debug("login failed: Bad credentials, please update credentials and restart plugin")
                raise exceptions.BadCredentials()
            else:
                utils.debug("login failed, unhandled reason: "+strData)
                raise exceptions.LoginFailure("login failed, unhandled reason: "+strData)

        else:
            self.__logged_in = False
            self.cookie = None
            utils.debug("login failed with unexpected status code: " + str(response.status_code))
            raise exceptions.LoginFailure("Login failed with unexpected status code: " + str(response.status_code))

        return self.__logged_in

    def _cloud_request(self, method, url, action, **kwargs):
        """Request to the Somfy cloud; a network error becomes a readable
        TahomaException instead of a raw requests/urllib3 exception."""
        try:
            return getattr(requests, method)(
                self.base_url_web + url, headers=self.headers_json,
                cookies=self.cookie, timeout=self.timeout, **kwargs)
        except requests.exceptions.RequestException as exp:
            utils.debug(action + " request failed: " + str(exp))
            raise exceptions.TahomaException("Network error during " + action + ": " + str(exp)) from exp

    def generate_token(self, pin):
        url_gen = "/enduser-mobile-web/enduserAPI/config/"+pin+"/local/tokens/generate"
        utils.debug("generate token: requesting a new local API token")
        utils.debug("generate token: cookie present = '" + str(bool(self.cookie)) + "'")
        response = self._cloud_request("get", url_gen, "generate token")
        utils.debug("generate token: response = '" + str(response) + "'")
        
        if response.status_code == 200:
            data = utils.response_json(response, "generate token")
            self.__token = data['token']
            self.headers_with_token["Authorization"] = "Bearer " + str(self.__token)
            utils.debug("succeeded to generate a local API token")
            return data
        elif ((response.status_code == 401) or (response.status_code == 400)):
            self.__logged_in = False
            self.cookie = None
            utils.debug("generate token failed: status = '" + str(response.status_code) + "'")
            utils.debug("failed to generate token")
            raise exceptions.LoginFailure("failed to generate token")
        else:
            utils.debug(f"generate token: unexpected status code {response.status_code}")
            raise exceptions.TahomaException(f"Failed to generate token: unexpected status {response.status_code}")

    @property
    def token(self):
        return self.__token

    @token.setter
    def token(self, t):
        """setter to allow external update of token"""
        self.__token = t
        self.headers_with_token["Authorization"] = "Bearer " + str(self.__token)
        utils.debug("headers_with_token updated with new token")

    def activate_token(self, pin, token):
        url_act = "/enduser-mobile-web/enduserAPI/config/"+pin+"/local/tokens"
        data_act = {"label": "Domoticz token", "token": token, "scope": "devmode"}
        response = self._cloud_request("post", url_act, "activate token", json=data_act)
        data = utils.response_json(response, "activate token")
        utils.debug("activate_token: response status: " + str(response.status_code))

        if response.status_code == 200:
            utils.debug("succeeded to activate the local API token")
            return data if isinstance(data, dict) else {}
        elif ((response.status_code == 401) or (response.status_code == 400)):
            self.__logged_in = False
            self.cookie = None
            utils.debug("failed to activate token")
            raise exceptions.LoginFailure("failed to activate token")
        else:
            utils.debug(f"activate token: unexpected status code {response.status_code}")
            raise exceptions.TahomaException(f"Failed to activate token: unexpected status {response.status_code}")

    def get_tokens(self, pin):
        """Metadata (label, uuid, gatewayCreationTime) of the local API tokens."""
        url = "/enduser-mobile-web/enduserAPI/config/" + pin + "/local/tokens/devmode"
        response = self._cloud_request("get", url, "get tokens")
        if response.status_code != 200:
            utils.handle_response(response, "get tokens")
        data = utils.response_json(response, "get tokens")
        return data if isinstance(data, list) else []

    def delete_token(self, pin, uuid):
        url = "/enduser-mobile-web/enduserAPI/config/" + pin + "/local/tokens/" + str(uuid)
        response = self._cloud_request("delete", url, "delete token")
        if response.status_code != 200:
            utils.handle_response(response, "delete token")


class SomfyBox(TahomaWebApi):
    def __init__(self, pin=None, port=8443, ip=None, verify=False):
        host = ip if ip else str(pin) + ".local"
        self.headers_url = dict(self.headers_url)
        self.headers_json = dict(self.headers_json)
        self.headers_with_token = {"Content-Type": "application/json"}
        self.base_url_local = "https://" + host + ":" + str(port) + "/enduser-mobile-web/1/enduserAPI"
        # False keeps the historical behavior of skipping certificate
        # verification (the TaHoma/Connexoon box uses a self-signed
        # certificate by default); a path string points at a CA bundle to
        # verify the hub's certificate against instead.
        self.verify = verify
        utils.debug("SomfyBox initialised")
        Domoticz.Log("TaHoma LOCAL client loaded")

    #setup endpoints
    def get_gateways(self):
        if self.token is None or self.token == "0":
            raise exceptions.TahomaException("No token has been provided")
        with _suppress_insecure_warning():
            response = requests.get(self.base_url_local + "/setup/gateways", headers=self.headers_with_token, verify=self.verify, timeout=self.timeout)
        utils.debug(response)
        if response.status_code == 200:
            data = utils.response_json(response, "get gateways")
            utils.debug("succeeded to get local API gateway information")
        else:
            utils.handle_response(response, "get gateways")
            data = {}
        return data

    def get_devices(self):
        utils.debug("start get devices")

        if self.token is None or self.token == "0":
            raise exceptions.TahomaException("No token has been provided")

        try:
            with _suppress_insecure_warning():
                response = requests.get(
                    self.base_url_local + "/setup/devices",
                    headers=self.headers_with_token,
                    verify=self.verify,
                    timeout=self.timeout
                )
        except requests.exceptions.RequestException as exp:
            raise exceptions.TahomaException(
                f"Failed to get devices: {exp}"
            ) from exp

        if response.status_code == 200:
            data = utils.response_json(response, "get devices")
            utils.debug(
                "get device response: status '" +
                str(response.status_code) +
                "' response body: '" +
                str(data) + "'"
            )
            utils.debug(
                "succeeded to get local API devices: " +
                str(data)
            )
        else:
            utils.handle_response(response, "get devices")
            data = []

        filtered_list = utils.filter_devices(data)

        return filtered_list


    #execution endpoints
    def send_command(self, json_data):
        if self.token is None or self.token == "0":
            raise exceptions.TahomaException("No token has been provided")
        utils.debug("Sending command to local api")
        utils.debug("onCommand: data '"+str(json_data)+"'")
        try:
            with _suppress_insecure_warning():
                response = requests.post(self.base_url_local + "/exec/apply", headers=self.headers_with_token, json=json_data, verify=self.verify, timeout=self.timeout)
        except requests.exceptions.RequestException as exp:
            utils.debug("Send command returns RequestException: " + str(exp))
            raise exceptions.TahomaException("Network error while sending command: " + str(exp)) from exp
        if response.status_code != 200:
            utils.handle_response(response, "send command")
        data = utils.response_json(response, "send command")
        utils.debug("command response: status '" + str(response.status_code) + "' response body: '"+str(data)+"'")
        utils.debug("succeeded to post command: " + str(data))
        return data
