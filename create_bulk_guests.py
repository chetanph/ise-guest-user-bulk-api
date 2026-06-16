#!/usr/bin/env python3
"""
Bulk-create ISE guest users from a CSV file via the ERS Bulk API (XML).

CSV columns required:
  firstName, lastName, userName, emailAddress, password,
  guestType, fromDate, toDate

  Dates must be in MM/DD/YYYY HH:MM format, e.g. 06/16/2026 00:00
  Passwords must meet the ISE password policy (default: min 4 numeric digits).

Credentials are read from environment variables or a .env file:
  ISE_HOST              - e.g. https://ise.example.com
  SPONSOR_USERNAME      - sponsor account username
  SPONSOR_PASSWORD      - sponsor account password
  APIUSER_USERNAME      - ERS admin account username
  APIUSER_PASSWORD      - ERS admin account password
  SPONSOR_PORTAL_NAME   - name of the Sponsor Portal (default: "Sponsor Portal (default)")

Usage:
  python3 create_bulk_guests.py guests.csv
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


import csv
import os
import sys
import time
import xml.etree.ElementTree as ET
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom import minidom

import requests
from dotenv import load_dotenv

requests.packages.urllib3.disable_warnings()
load_dotenv()

ISE_HOST = os.environ["ISE_HOST"]
SPONSOR_AUTH = (os.environ["SPONSOR_USERNAME"], os.environ["SPONSOR_PASSWORD"])
APIUSER_AUTH = (os.environ["APIUSER_USERNAME"], os.environ["APIUSER_PASSWORD"])
SPONSOR_PORTAL_NAME = os.environ.get("SPONSOR_PORTAL_NAME", "Sponsor Portal (default)")

BASE_URL = f"{ISE_HOST}/ers/config"

# Namespace constants
NS4 = "identity.ers.ise.cisco.com"
NS5 = "trustsec.ers.ise.cisco.com"
NS6 = "sxp.ers.ise.cisco.com"
NS7 = "anc.ers.ise.cisco.com"
NS8 = "network.ers.ise.cisco.com"
ERS = "ers.ise.cisco.com"
XS = "http://www.w3.org/2001/XMLSchema"

BULK_CONTENT_TYPE = "application/vnd.com.cisco.ise.identity.guestuser.2.0+xml"
MAX_BULK_SIZE = 500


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


def read_csv(csv_path):
    """Read guest user records from a CSV file."""
    guests = []
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            guests.append(
                {
                    "firstName": row["firstName"],
                    "lastName": row["lastName"],
                    "userName": row["userName"],
                    "emailAddress": row["emailAddress"],
                    "password": row["password"],
                    "guestType": row.get("guestType", "Contractor (default)"),
                    "fromDate": row["fromDate"],
                    "toDate": row["toDate"],
                }
            )
    return guests


def build_bulk_xml(guests, portal_id):
    """
    Build the bulk-create XML payload.

    ISE enforces strict XSD element ordering:
      guestuser:       customFields, guestAccessInfo, guestInfo, guestType, portalId
      guestAccessInfo: fromDate, location, toDate, validDays
      guestInfo:       emailAddress, enabled, firstName, lastName, password, userName
    """
    root = Element(
        f"{{{NS4}}}guestUserBulkRequest",
        {
            "operationType": "create",
            "resourceMediaType": "vnd.com.cisco.ise.identity.guestuser.2.0+xml",
            "xmlns:ns6": NS6,
            "xmlns:ns5": NS5,
            "xmlns:ns8": NS8,
            "xmlns:ns7": NS7,
            "xmlns:ers": ERS,
            "xmlns:xs": XS,
            "xmlns:ns4": NS4,
        },
    )

    resources_list = SubElement(root, f"{{{NS4}}}resourcesList")

    for user in guests:
        guestuser = SubElement(resources_list, f"{{{NS4}}}guestuser")

        cf = SubElement(guestuser, "customFields")
        cf.text = " "  # required by schema; may be empty but not absent

        ai = SubElement(guestuser, "guestAccessInfo")
        SubElement(ai, "fromDate").text = user["fromDate"]
        SubElement(ai, "location").text = "San Jose"
        SubElement(ai, "toDate").text = user["toDate"]
        SubElement(ai, "validDays").text = "1"

        gi = SubElement(guestuser, "guestInfo")
        SubElement(gi, "emailAddress").text = user["emailAddress"]
        SubElement(gi, "enabled").text = "true"
        SubElement(gi, "firstName").text = user["firstName"]
        SubElement(gi, "lastName").text = user["lastName"]
        SubElement(gi, "password").text = user["password"]
        SubElement(gi, "userName").text = user["userName"]

        SubElement(guestuser, "guestType").text = user["guestType"]
        SubElement(guestuser, "portalId").text = portal_id

    rough = tostring(root, "utf-8")
    return minidom.parseString(rough).toxml(encoding="UTF-8").decode("utf-8")


def submit_bulk(xml_payload):
    """Submit the bulk request and return the bulk job ID."""
    resp = requests.put(
        f"{BASE_URL}/guestuser/bulk/submit",
        headers={"Content-Type": BULK_CONTENT_TYPE, "Accept": BULK_CONTENT_TYPE},
        auth=SPONSOR_AUTH,
        data=xml_payload.encode("utf-8"),
        verify=False,
        timeout=10,
    )
    if resp.status_code != 202:
        print(f"ERROR {resp.status_code}:\n{resp.text}")
        sys.exit(1)
    location = resp.headers.get("Location", "")
    return location.rstrip("/").split("/")[-1]


def poll_bulk_status(bulk_id, interval=3):
    """Poll until the bulk job completes, then print per-record results."""
    ns = {"ers": "ers.ise.cisco.com"}
    while True:
        resp = requests.get(
            f"{BASE_URL}/guestuser/bulk/{bulk_id}",
            headers={"Accept": BULK_CONTENT_TYPE},
            auth=SPONSOR_AUTH,
            verify=False,
            timeout=10,
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        status = root.get("executionStatus")
        if status != "IN_PROGRESS":
            break
        print(f"    Status: IN_PROGRESS — checking again in {interval}s...")
        time.sleep(interval)

    success = root.get("successCount")
    fail = root.get("failCount")
    total = root.get("resourcesCount")
    print(f"\n    Status: {status}")
    print(f"    Total: {total}  |  Success: {success}  |  Failed: {fail}")

    for item in root.findall(".//ers:resourceStatus", ns):
        exec_el = item.find("resourceExecutionStatus")
        exec_status = exec_el.text if exec_el is not None else "—"
        line = f"      [{exec_status}] id={item.get('id', '—')}"
        root_cause = item.get("rootCause", "")
        if root_cause:
            line += f"\n               {root_cause}"
        print(line)


def main():
    if len(sys.argv) != 2:
        print(f"Usage: python3 {sys.argv[0]} <guests.csv>")
        sys.exit(1)

    csv_path = sys.argv[1]

    print(f"==> Fetching Sponsor Portal '{SPONSOR_PORTAL_NAME}'...")
    portal_id = get_sponsor_portal_id()
    print(f"    Portal ID: {portal_id}")

    print(f"\n==> Reading guest users from {csv_path}...")
    guests = read_csv(csv_path)
    print(f"    {len(guests)} guest(s) loaded")

    if len(guests) > MAX_BULK_SIZE:
        print(
            f"ERROR: CSV contains {len(guests)} records; bulk API limit is {MAX_BULK_SIZE}"
        )
        sys.exit(1)

    print("\n==> Building XML payload...")
    xml_payload = build_bulk_xml(guests, portal_id)

    print("\n==> Submitting bulk request...")
    bulk_id = submit_bulk(xml_payload)
    print(f"    Bulk job accepted. Bulk ID: {bulk_id}")

    print("\n==> Polling for completion...")
    poll_bulk_status(bulk_id)


if __name__ == "__main__":
    main()
