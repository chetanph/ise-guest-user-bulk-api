#!/usr/bin/env python3
"""
Create a single ISE guest user via the ERS API (JSON).

Credentials are read from environment variables or a .env file:
  ISE_HOST              - e.g. https://ise.example.com
  SPONSOR_USERNAME      - sponsor account username
  SPONSOR_PASSWORD      - sponsor account password
  APIUSER_USERNAME      - ERS admin account username
  APIUSER_PASSWORD      - ERS admin account password
  SPONSOR_PORTAL_NAME   - name of the Sponsor Portal (default: "Sponsor Portal (default)")

Usage:
  python3 create_single_guest.py
"""

# Copyright (c) 2026 Cisco and/or its affiliates.
#
# This software is licensed to you under the terms of the Cisco Sample
# Code License, Version 1.1 (the "License"). You may obtain a copy of the
# License at
#
#                https://developer.cisco.com/docs/licenses
#
# All use of the material herein must be in accordance with the terms of
# the License. All rights not expressly granted by the License are
# reserved. Unless required by applicable law or agreed to separately in
# writing, software distributed under the License is distributed on an "AS
# IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express
# or implied


import json
import os

import requests
from dotenv import load_dotenv

requests.packages.urllib3.disable_warnings()
load_dotenv()

ISE_HOST = os.environ["ISE_HOST"]
SPONSOR_AUTH = (os.environ["SPONSOR_USERNAME"], os.environ["SPONSOR_PASSWORD"])
APIUSER_AUTH = (os.environ["APIUSER_USERNAME"], os.environ["APIUSER_PASSWORD"])
SPONSOR_PORTAL_NAME = os.environ.get("SPONSOR_PORTAL_NAME", "Sponsor Portal (default)")

BASE_URL = f"{ISE_HOST}/ers/config"


def get_sponsor_portal_id():
    """Return the ID of the Sponsor Portal matching SPONSOR_PORTAL_NAME."""
    resp = requests.get(
        f"{BASE_URL}/sponsorportal",
        headers={"Accept": "application/json"},
        auth=APIUSER_AUTH,
        verify=False,
        timeout=10,
    )
    resp.raise_for_status()
    resources = resp.json()["SearchResult"]["resources"]
    for portal in resources:
        if portal["name"] == SPONSOR_PORTAL_NAME:
            return portal["id"]
    available = [p["name"] for p in resources]
    raise RuntimeError(
        f"Sponsor Portal '{SPONSOR_PORTAL_NAME}' not found. "
        f"Available portals: {available}"
    )


def create_guest_user(portal_id):
    """POST a single guest user and return the new guest ID."""
    payload = {
        "GuestUser": {
            "guestType": "Contractor (default)",
            "portalId": portal_id,
            "reasonForVisit": "Testing ISE Guest API",
            "guestInfo": {
                "firstName": "Test",
                "lastName": "User",
                "emailAddress": "testuser@example.com",
                "enabled": True,
                "notificationLanguage": "English",
                "smsServiceProvider": "Global Default",
            },
            "guestAccessInfo": {
                "fromDate": "06/16/2026 00:00",
                "toDate": "06/17/2026 23:59",
                "validDays": 1,
                "location": "San Jose",
            },
        }
    }
    resp = requests.post(
        f"{BASE_URL}/guestuser",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        auth=SPONSOR_AUTH,
        data=json.dumps(payload),
        verify=False,
        timeout=10,
    )
    resp.raise_for_status()
    location = resp.headers.get("Location", "")
    return location.rstrip("/").split("/")[-1]


def get_guest_user(guest_id):
    """Fetch a guest user by ID and return the parsed JSON."""
    resp = requests.get(
        f"{BASE_URL}/guestuser/{guest_id}",
        headers={"Accept": "application/json"},
        auth=SPONSOR_AUTH,
        verify=False,
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()


def main():
    print("==> Fetching Sponsor Portal ID...")
    portal_id = get_sponsor_portal_id()
    print(f"    Portal ID: {portal_id}")

    print("\n==> Creating guest user...")
    guest_id = create_guest_user(portal_id)
    print(f"    Guest user created. ID: {guest_id}")

    print("\n==> Validating — fetching created guest user...")
    guest = get_guest_user(guest_id)
    print(json.dumps(guest, indent=2))


if __name__ == "__main__":
    main()
