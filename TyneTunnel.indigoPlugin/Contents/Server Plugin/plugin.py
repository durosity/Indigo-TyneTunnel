#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import indigo
import requests
import webbrowser
import threading
import time
from datetime import datetime, timezone

GRAPHQL_ENDPOINT = "https://api.tt2.co.uk/graphql"
GRAPHQL_HEADERS  = {
    "Content-Type": "application/json",
    "Origin": "https://account.tt2.co.uk",
}

SIGN_IN_MUTATION = """
mutation SignIn($email: String!, $password: String!) {
    signIn(email: $email, password: $password) {
        jwt {
            token
            tokenExpiresAt
            refreshExpiresAt
        }
    }
}
"""

REFRESH_MUTATION = """
mutation {
    refreshToken {
        token
        tokenExpiresAt
        refreshExpiresAt
    }
}
"""

ACCOUNT_QUERY = """
query {
    me {
        customer {
            accounts(first: 10) {
                edges {
                    node {
                        id
                        label
                        reference
                        balance
                    }
                }
            }
        }
    }
}
"""


class Plugin(indigo.PluginBase):

    def __init__(self, pluginId, pluginDisplayName, pluginVersion, pluginPrefs):
        super().__init__(pluginId, pluginDisplayName, pluginVersion, pluginPrefs)
        self.debug = pluginPrefs.get("showDebugInfo", False)
        self._tokens   = {}   # devId -> {token, tokenExpiresAt, refreshExpiresAt}
        self._timers   = {}   # devId -> threading.Timer
        self._lock     = threading.Lock()

    # ------------------------------------------------------------------
    # Indigo lifecycle
    # ------------------------------------------------------------------

    def startup(self):
        self.debugLog("Tyne Tunnel plugin starting up")

    def shutdown(self):
        self.debugLog("Tyne Tunnel plugin shutting down")
        for devId, timer in self._timers.items():
            timer.cancel()

    def deviceStartComm(self, dev):
        self.debugLog(f"Starting device: {dev.name}")
        dev.updateStateOnServer("status", "Connecting…")
        self._scheduleUpdate(dev, delay=2)

    def deviceStopComm(self, dev):
        self.debugLog(f"Stopping device: {dev.name}")
        self._cancelTimer(dev.id)
        with self._lock:
            self._tokens.pop(dev.id, None)

    def didDeviceCommPropertyChange(self, origDev, newDev):
        return (
            origDev.pluginProps.get("email")              != newDev.pluginProps.get("email")   or
            origDev.pluginProps.get("password")           != newDev.pluginProps.get("password") or
            origDev.pluginProps.get("pollingInterval")    != newDev.pluginProps.get("pollingInterval") or
            origDev.pluginProps.get("lowBalanceThreshold") != newDev.pluginProps.get("lowBalanceThreshold")
        )

    def closedDeviceConfigUi(self, valuesDict, userCancelled, typeId, devId):
        if not userCancelled:
            dev = indigo.devices[devId]
            # Clear cached token so next poll re-authenticates
            with self._lock:
                self._tokens.pop(devId, None)
            self._cancelTimer(devId)
            self._scheduleUpdate(dev, delay=2)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def refreshAccount(self, action):
        dev = indigo.devices[action.deviceId]
        self._cancelTimer(dev.id)
        self._updateDevice(dev)

    # ------------------------------------------------------------------
    # Scheduling
    # ------------------------------------------------------------------

    def _scheduleUpdate(self, dev, delay=None):
        self._cancelTimer(dev.id)
        if delay is None:
            try:
                delay = int(dev.pluginProps.get("pollingInterval", 30)) * 60
            except (ValueError, TypeError):
                delay = 1800
        timer = threading.Timer(delay, self._timerFired, args=[dev.id])
        timer.daemon = True
        timer.start()
        with self._lock:
            self._timers[dev.id] = timer

    def _cancelTimer(self, devId):
        with self._lock:
            timer = self._timers.pop(devId, None)
        if timer:
            timer.cancel()

    def _timerFired(self, devId):
        try:
            dev = indigo.devices[devId]
            self._updateDevice(dev)
        except Exception as e:
            self.errorLog(f"Timer error for device {devId}: {e}")

    # ------------------------------------------------------------------
    # GraphQL helpers
    # ------------------------------------------------------------------

    def _graphql(self, query, variables=None, token=None):
        payload = {"query": query}
        if variables:
            payload["variables"] = variables
        headers = dict(GRAPHQL_HEADERS)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        resp = requests.post(GRAPHQL_ENDPOINT, json=payload, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if "errors" in data:
            raise Exception(f"GraphQL errors: {data['errors']}")
        return data.get("data", {})

    def _signIn(self, dev):
        email    = dev.pluginProps.get("email", "").strip()
        password = dev.pluginProps.get("password", "").strip()
        if not email or not password:
            raise Exception("Email or password not configured")
        self.debugLog(f"Signing in for device: {dev.name}")
        data = self._graphql(SIGN_IN_MUTATION, variables={"email": email, "password": password})
        jwt  = data["signIn"]["jwt"]
        with self._lock:
            self._tokens[dev.id] = jwt
        self.debugLog(f"Sign-in successful, token expires: {jwt['tokenExpiresAt']}")
        return jwt["token"]

    def _refreshToken(self, dev, token):
        self.debugLog(f"Refreshing token for device: {dev.name}")
        try:
            data = self._graphql(REFRESH_MUTATION, token=token)
            jwt  = data["refreshToken"]
            with self._lock:
                self._tokens[dev.id] = jwt
            self.debugLog(f"Token refreshed, expires: {jwt['tokenExpiresAt']}")
            return jwt["token"]
        except Exception as e:
            self.debugLog(f"Token refresh failed ({e}), will re-authenticate")
            return self._signIn(dev)

    def _getToken(self, dev):
        with self._lock:
            jwt = self._tokens.get(dev.id)
        if not jwt:
            return self._signIn(dev)

        # Check if token is close to expiry (within 5 minutes)
        try:
            expires_str = jwt.get("tokenExpiresAt", "")
            if expires_str:
                # Parse ISO 8601 — strip microseconds if present
                expires_str = expires_str.replace("Z", "+00:00")
                expires_at  = datetime.fromisoformat(expires_str)
                now         = datetime.now(timezone.utc)
                if (expires_at - now).total_seconds() < 300:
                    return self._refreshToken(dev, jwt["token"])
        except Exception as e:
            self.debugLog(f"Token expiry check failed: {e}")

        return jwt["token"]

    # ------------------------------------------------------------------
    # Core update
    # ------------------------------------------------------------------

    def _updateDevice(self, dev):
        try:
            token = self._getToken(dev)
            data  = self._graphql(ACCOUNT_QUERY, token=token)

            edges = (
                data
                .get("me", {})
                .get("customer", {})
                .get("accounts", {})
                .get("edges", [])
            )

            if not edges:
                raise Exception("No accounts found for this user")

            # Use the first account
            account = edges[0]["node"]
            balance_pence = int(account.get("balance", 0))
            label         = account.get("label", "")
            reference     = account.get("reference", "")

            balance_pounds = f"£{balance_pence / 100:.2f}"

            try:
                threshold = int(dev.pluginProps.get("lowBalanceThreshold", 1000))
            except (ValueError, TypeError):
                threshold = 1000
            low_balance = balance_pence < threshold


            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            dev.updateStateOnServer("displayState",     balance_pounds)
            dev.updateStateOnServer("balance",          balance_pence)
            dev.updateStateOnServer("balancePounds",    balance_pounds)
            dev.updateStateOnServer("accountLabel",     label)
            dev.updateStateOnServer("accountReference", reference)
            dev.updateStateOnServer("lowBalance",       low_balance)
            dev.updateStateOnServer("lastUpdated",      now)
            dev.updateStateOnServer("status",           "OK")

            # Set display state image
            if low_balance:
                dev.updateStateImageOnServer(indigo.kStateImageSel.SensorTripped)
            else:
                dev.updateStateImageOnServer(indigo.kStateImageSel.SensorOn)

            self.debugLog(f"{dev.name}: balance={balance_pounds}, low={low_balance}")

        except Exception as e:
            self.errorLog(f"Error updating {dev.name}: {e}")
            try:
                dev.updateStateOnServer("status", f"Error: {e}")
                dev.updateStateImageOnServer(indigo.kStateImageSel.SensorOff)
            except Exception:
                pass
            # On auth errors, clear the token so next attempt re-authenticates
            if "401" in str(e) or "unauthenticated" in str(e).lower() or "jwt" in str(e).lower():
                with self._lock:
                    self._tokens.pop(dev.id, None)

        finally:
            self._scheduleUpdate(dev)

    # ------------------------------------------------------------------
    # Prefs
    # ------------------------------------------------------------------

    def aboutPlugin(self, valuesDict=None, typeId=None):
        webbrowser.open("https://github.com/durosity/Indigo-TyneTunnel/")

    def closedPrefsConfigUi(self, valuesDict, userCancelled):
        if not userCancelled:
            self.debug = valuesDict.get("showDebugInfo", False)
