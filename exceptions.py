"""Tahoma exceptions."""


class TahomaException(Exception):
    """Base class for exceptions."""
    def __init__(self, message="Error message not defined"):
        self.message = message
        super().__init__(self.message)


class TooManyRetries(TahomaException):
    """Too many retries to call API"""
    def __init__(self):
        self.message = "Failed to call Tahoma/Somfy API (too many retries)"
        super().__init__(self.message)

class LoginFailure(TahomaException):
    """failed to login to API"""
    def __init__(self, login_message = "Failed to login"):
        self.message = login_message
        super().__init__(self.message)


class BadCredentials(LoginFailure):
    """Somfy account rejected the username/password. Not retried: repeated
    attempts can get the account blocked."""
    def __init__(self):
        super().__init__("Bad credentials, please update credentials and restart plugin")


class AuthenticationFailure(TahomaException):
    """401 Unauthorized – token or credentials rejected by the local API."""
    def __init__(self, action=""):
        self.message = "Authentication failed" + (f" during {action}" if action else "")
        super().__init__(self.message)
    
