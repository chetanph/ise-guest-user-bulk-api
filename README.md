# Cisco ISE Guest User Bulk Creation with Python and the ERS API

Managing guest accounts in Cisco Identity Services Engine (ISE) is a common operational task for
network engineers. Whether onboarding a handful of contractors or provisioning hundreds of event
attendees, doing it manually through the Sponsor Portal quickly becomes a bottleneck. In this
article we walk through automating guest user creation using the ISE **External RESTful Services
(ERS) API** — from a single user all the way to a bulk import of up to 500 — using Python.

Below scripts are tested with Cisco ISE version 3.4 patch 3.

---

## What We're Building

Three Python scripts, each handling one step of the workflow:

| Script | Purpose |
|---|---|
| `create_single_guest.py` | Create one guest user via a JSON POST |
| `create_bulk_guests.py` | Bulk-create guests from a CSV file, then poll until complete |

---

## Prerequisites

### ISE Configuration

1. **Enable ERS API:** Administration > System > Settings > ERS Settings > Enable ERS for Read/Write
2. **ERS Admin account** (`apiuser`): Administration > System > Admin Access > Administrators — add
   to the *ERS Admin* group. This account is used for read-only lookups (portal IDs, guest types).
3. **Sponsor account** (`sponsor`): Guest Access > Portals & Components > Sponsor Groups — ensure
   the account belongs to a group with guest creation permissions (e.g., `ALL_ACCOUNTS (default)`).
   This account is used for all guest create/delete/bulk operations.

### Python Dependencies

```bash
pip install requests python-dotenv
```

### Environment Variables

Create a `.env` file in the project directory (see `env.example`):

```ini
ISE_HOST=https://ise.example.com
SPONSOR_USERNAME=sponsor
SPONSOR_PASSWORD=your_sponsor_password
APIUSER_USERNAME=apiuser
APIUSER_PASSWORD=your_apiuser_password
SPONSOR_PORTAL_NAME=Sponsor Portal (default)
```

The scripts load these with `python-dotenv`. All API calls use the `requests` library with
`auth=(username, password)`.

---

## Two Credential Sets

ISE distinguishes between ERS admin operations and Sponsor operations — and not all accounts can do
both:

| Credential | Role | Can Access |
|---|---|---|
| `apiuser` (ERS Admin) | Read ISE configuration | Portal IDs, guest types, network access policies |
| `sponsor` | Manage guest accounts | Create, update, delete, bulk operations on guest users |

A common mistake is using the ERS Admin account for guest user creation — ISE will return a `401`
because only sponsor-group accounts are authorized for those endpoints.

---

## Getting Your Sponsor Portal ID

ISE has two portal types that are easy to confuse:

- **Sponsored Guest Portal** — the self-service portal where guests log in
- **Sponsor Portal** — the management portal used by sponsors (and the API) to create and manage
  guest accounts

Guest user creation always requires the **Sponsor Portal** ID. The scripts look it up automatically
at runtime by matching the `SPONSOR_PORTAL_NAME` environment variable against the list returned by
the ERS API:

```python
SPONSOR_PORTAL_NAME = os.environ.get("SPONSOR_PORTAL_NAME", "Sponsor Portal (default)")

def get_sponsor_portal_id():
    resp = requests.get(
        f"{BASE_URL}/sponsorportal",
        headers={"Accept": "application/json"},
        auth=APIUSER_AUTH,
        verify=False,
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
```

The default portal name in a fresh ISE deployment is `Sponsor Portal (default)`, but most production
environments create a custom portal entry with environment specific configuration. If the name
doesn't match, the script exits with a helpful error that lists every available Sponsor Portal so
you can correct the value in `.env`:

```
RuntimeError: Sponsor Portal 'My Old Portal Name' not found.
Available portals: ['Corporate Sponsor Portal', 'Events Sponsor Portal']
```

Using the wrong portal *type* (e.g., a Sponsored Guest Portal ID) returns a descriptive `400` error
from ISE: *"8d11a78f... is the portalID of a Guest portal."*

---

## Step 1 — Create a Single Guest User

The single-user endpoint accepts JSON, making it easy to work with:

```python
payload = {
    "GuestUser": {
        "guestType": "Contractor (default)",
        "portalId": portal_id,
        "guestInfo": {
            "firstName": "Test",
            "lastName": "User",
            "emailAddress": "testuser@example.com",
            "enabled": True,
            "notificationLanguage": "English",
            "smsServiceProvider": "Global Default",
        },
        "guestAccessInfo": {
            "fromDate": "06/16/2026 00:00",  # MM/DD/YYYY HH:MM
            "toDate":   "06/17/2026 23:59",
            "validDays": 1,
            "location": "San Jose",
        },
    }
}

resp = requests.post(
    f"{ISE_HOST}/ers/config/guestuser",
    headers={"Content-Type": "application/json", "Accept": "application/json"},
    auth=("sponsor", "password"),
    data=json.dumps(payload),
    verify=False,
)
# 201 Created — new guest ID is in the Location header
guest_id = resp.headers["Location"].split("/")[-1]
```

When you omit the `password` field from `guestInfo`, ISE auto-generates a compliant password
according to the portal's policy.

Run the script:

```bash
python3 create_single_guest.py
```

```
==> Fetching Sponsor Portal 'Sponsor Portal (default)'...
    Portal ID: 1f789a00-ad9d-4ec0-9a47-ce4909a65db2

==> Creating guest user...
    Guest user created. ID: ae276f24-b69e-4c14-9800-59eb43623b59

==> Validating — fetching created guest user...
{
  "GuestUser": {
    "id": "ae276f24-b69e-4c14-9800-59eb43623b59",
    "name": "tuser",
    ...
  }
}
```

---

## Step 2 — Bulk Create Guest Users

The bulk API can create up to **500 guest users in a single request**, which makes it ideal for
event onboarding or contractor batches.

### The CSV Format

Prepare a CSV with one row per guest:

```csv
firstName,lastName,userName,emailAddress,password,guestType,fromDate,toDate
John,Smith,jsmith,jsmith@example.com,Pass1234,Contractor (default),06/16/2026 00:00,06/17/2026 23:59
Jane,Doe,jdoe,jdoe@example.com,Pass1234,Contractor (default),06/16/2026 00:00,06/17/2026 23:59
```

Unlike the single-user endpoint, the bulk API **requires a password** for each record. The default
ISE guest password policy requires at minimum **4 numeric characters** (no uppercase or special
character requirement by default).

### Why XML?

The bulk API does not accept JSON — XML is the only supported format. The correct root element is
`ns4:guestUserBulkRequest` in the `identity.ers.ise.cisco.com` namespace. This is a common source of
`400` errors.

### Strict Element Ordering

ISE enforces strict XSD element ordering throughout the payload. Elements in the wrong sequence
return a `400 Bad Request` with a message like *"The element X is not expected here."*

The required order for each `guestuser` entry:

```
guestuser
├── customFields          ← required, even if empty (use a single space)
├── guestAccessInfo
│   ├── fromDate
│   ├── location
│   ├── toDate
│   └── validDays
├── guestInfo
│   ├── emailAddress
│   ├── enabled
│   ├── firstName
│   ├── lastName
│   ├── password
│   └── userName
├── guestType
└── portalId
```

The script builds the XML programmatically using Python's `xml.etree.ElementTree`, which naturally
enforces insertion order:

```python
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom import minidom

NS4 = "identity.ers.ise.cisco.com"

root = Element(
    f"{{{NS4}}}guestUserBulkRequest",
    {
        "operationType": "create",
        "resourceMediaType": "vnd.com.cisco.ise.identity.guestuser.2.0+xml",
        "xmlns:ns4": NS4,
        "xmlns:ers": "ers.ise.cisco.com",
        # ... other namespace declarations
    },
)
resources_list = SubElement(root, f"{{{NS4}}}resourcesList")

for user in guests:
    gu = SubElement(resources_list, f"{{{NS4}}}guestuser")

    cf = SubElement(gu, "customFields")
    cf.text = " "

    ai = SubElement(gu, "guestAccessInfo")
    SubElement(ai, "fromDate").text  = user["fromDate"]
    SubElement(ai, "location").text  = "San Jose"
    SubElement(ai, "toDate").text    = user["toDate"]
    SubElement(ai, "validDays").text = "1"

    gi = SubElement(gu, "guestInfo")
    SubElement(gi, "emailAddress").text = user["emailAddress"]
    SubElement(gi, "enabled").text      = "true"
    SubElement(gi, "firstName").text    = user["firstName"]
    SubElement(gi, "lastName").text     = user["lastName"]
    SubElement(gi, "password").text     = user["password"]
    SubElement(gi, "userName").text     = user["userName"]

    SubElement(gu, "guestType").text = user["guestType"]
    SubElement(gu, "portalId").text  = portal_id
```

### Submitting the Request and Waiting for Results

The bulk endpoint uses `PUT` (not `POST`) with the vendor-specific content type. After receiving a
`202 Accepted`, the script extracts the bulk job ID from the `Location` header and immediately
begins polling for completion:

```python
import time
import xml.etree.ElementTree as ET

def submit_bulk(xml_payload):
    resp = requests.put(
        f"{ISE_HOST}/ers/config/guestuser/bulk/submit",
        headers={
            "Content-Type": "application/vnd.com.cisco.ise.identity.guestuser.2.0+xml",
            "Accept":       "application/vnd.com.cisco.ise.identity.guestuser.2.0+xml",
        },
        auth=("sponsor", "password"),
        data=xml_payload.encode("utf-8"),
        verify=False,
    )
    # 202 Accepted — bulk ID is in the Location header
    return resp.headers["Location"].split("/")[-1]

def poll_bulk_status(bulk_id, interval=3):
    ns = {"ers": "ers.ise.cisco.com"}
    while True:
        resp = requests.get(
            f"{ISE_HOST}/ers/config/guestuser/bulk/{bulk_id}",
            headers={"Accept": "application/vnd.com.cisco.ise.identity.guestuser.2.0+xml"},
            auth=("sponsor", "password"),
            verify=False,
        )
        root = ET.fromstring(resp.text)
        if root.get("executionStatus") != "IN_PROGRESS":
            break
        time.sleep(interval)
    # print per-record results
    for item in root.findall(".//ers:resourceStatus", ns):
        exec_el = item.find("resourceExecutionStatus")
        print(f"  [{exec_el.text}] id={item.get('id', '—')}")
```

Run the script:

```bash
python3 create_bulk_guests.py guests_sample.csv
```

```
==> Fetching Sponsor Portal 'Sponsor Portal (default)'...
    Portal ID: 1f789a00-ad9d-4ec0-9a47-ce4909a65db2

==> Reading guest users from guests_sample.csv...
    3 guest(s) loaded

==> Building XML payload...

==> Submitting bulk request...
    Bulk job accepted. Bulk ID: 1781632417372

==> Polling for completion...

    Status: COMPLETED
    Total: 3  |  Success: 3  |  Failed: 0
      [SUCCESS] id=f858f624-6eaf-46d3-837e-7e3122916acf
      [SUCCESS] id=8ceccb29-81d1-4a55-88cb-ea3bc751c2cd
      [SUCCESS] id=e27abe03-09f3-4cc0-89b2-a64081eeb245
```

`executionStatus` is `IN_PROGRESS` while the job runs and `COMPLETED` once finished. Failures
include a `rootCause` message in the response explaining the issue (e.g., a username that already
exists, or a password that doesn't meet policy).

---

## Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| `401 Unauthorized` | Wrong credentials or account type | Use `sponsor` for guest create, `apiuser` for config lookups |
| `400` "Cannot find the declaration of element" | Wrong XML root element or namespace | Use `ns4:guestUserBulkRequest` with `xmlns:ns4="identity.ers.ise.cisco.com"` |
| `400` "The element X is not expected here" | Wrong child element ordering | Follow the strict schema order documented above |
| `400` "is the portalID of a Guest portal" | Used Sponsored Guest Portal ID | Query `/ers/config/sponsorportal` — not `/ers/config/sponsoredguestportal` |
| `400` "password does not meet policy" | Too few numeric characters | Default policy requires min 4 digits — use e.g. `Pass1234` |
| `415 Unsupported Media Type` | Wrong Content-Type header | Use `application/vnd.com.cisco.ise.identity.guestuser.2.0+xml` for bulk |
| `503` | Another bulk job is already running | Wait for it to complete before submitting a new one |
| `RuntimeError: Sponsor Portal '...' not found` | `SPONSOR_PORTAL_NAME` doesn't match any portal | The error lists available portal names — update `.env` accordingly |

---

## Limitations

- **One concurrent bulk job** — ISE processes only one at a time; a second submission returns `503`
- **500 records per request** — split larger batches and submit sequentially
- **Execution order is not guaranteed** within a bulk job
- **Bulk endpoint is XML-only** — JSON payloads are not supported

## Reference

- [Setting up ERS for Sponsor Access](https://developer.cisco.com/docs/identity-services-engine/latest/setting-up/#setting-up-ers-for-sponsor-access)
- [Cisco ISE Guest User ERS API](https://developer.cisco.com/docs/identity-services-engine/latest/guestuser/)

---

## Summary

The ISE ERS API makes guest user automation straightforward once you know the quirks: use the
correct `sponsor` credentials (not the ERS admin account), match `SPONSOR_PORTAL_NAME` exactly to
the portal name configured in your ISE deployment, and respect the strict XSD element ordering in
bulk XML payloads. With these scripts you can go from a CSV export to hundreds of provisioned guest
accounts in a single API call — with per-record status reported back in the same run.
