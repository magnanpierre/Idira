# Install the Privilege Cloud connector (one time, about 20 minutes)

The only step of the rotation scenario with no API: the connector's registration needs an
interactive sign-in to the tenant. Everything before and after it is scripted.

**Already done by the scripts:** the Windows host `medcare-week-connector`
(same subnet as the Linux host, no inbound access), its
random Administrator password in Parameter Store, and the PostgreSQL ODBC
drivers, 64-bit and 32-bit (CPM's password changer is 32-bit): psqlODBC
REL-18_00_0005 from ftp.postgresql.org, installed through SSM.
The project publishes no checksums beside the installers; the ones installed
were `psqlodbc_x64.msi` SHA-256 `56345B91…D30597A9` and `psqlodbc_x86.msi`
`54564528…6C50B79A`. The connector reached `<host-private-ip>:5432`.

## 1. Open the desktop

1. AWS console, your account and region →
   **Systems Manager → Fleet Manager** → select `medcare-week-connector` →
   **Node actions → Connect → Connect with Remote Desktop**.
2. Authentication type **User credentials**. User `Administrator`. The
   password: **Systems Manager → Parameter Store →
   `/medcare-week/connector/administrator-password` → Show decrypted value**.
   Copy it into the form, not anywhere else.

## 2. Install the connector

On the Windows desktop, in **Edge**:

1. Sign in to `https://<tenant-subdomain>.cyberark.cloud` as an administrator.
2. Open **Connector management** (the platform's settings) → **Add a
   connector**. Choose **Windows** and the **Privilege Cloud** components
   (if the page offers **CPM**, install it. Tenants on the Secrets Rotation Service need nothing extra; PSM is not used).
3. **Connector pool**: create or pick a pool whose identifier is a **DNS
   name**, for example `medcare-week.connectors.internal`. An IP address is
   refused later, at registration, with an unhelpful error.
4. Follow the page: it gives a download (or a PowerShell command with a
   one-time token). Run it on this desktop **as Administrator** and accept the
   defaults. The installer runs its own prerequisite checks; let it fix what it
   offers to.
5. Wait for the page to show the connector **Connected** / **Healthy**.

## 3. Create the network

The Secrets Rotation Service sends a job to the pool of the **account's
network**. An account with no network falls to the `default` pool, the job is
never dispatched, and nothing is logged on the connector.

In **Setup → Connector management**, create a network under **My networks**, for
example `medcare-week-network`, and assign it to your connector pool.

## 4. Create the accounts

Prepare the database accounts:

```bash
make scenario3-prepare
```

An account's network cannot be set by API and cannot be edited later, so create
each account **in the console**, on the `PostgreSQL` platform, with that network:

| Account | Safe |
|---|---|
| `ehr_admin` | `MedCare-EHR-Admin` |
| `ehr_hl7_a`, `ehr_hl7_b` | `MedCare-EHR-HL7` |
| `ehr_pharm_a`, `ehr_pharm_b` | `MedCare-EHR-Pharmacy` |
| `ehr_tele_a`, `ehr_tele_b` | `MedCare-EHR-Telehealth` |

Each uses the Linux host's private address (`make outputs`), port `5432` and
database `ehr`. `ehr_admin`'s password is in Parameter Store under
`/medcare-week/monday/ehr-admin`. The others can start with any value that
meets the platform's policy. Link `ehr_admin` to each as its reconcile account.

Then have the vault take each one over, and check the results:

```bash
for r in ehr_hl7_a ehr_hl7_b ehr_pharm_a ehr_pharm_b ehr_tele_a ehr_tele_b; do .venv/bin/python tenant/privilegecloud.py reconcile $r; done
.venv/bin/python tenant/privilegecloud.py status
```

## If something goes wrong

| Symptom | Likely cause |
|---|---|
| Fleet Manager cannot connect | the instance is still booting (first boot is about 5 minutes), or the password was copied with a trailing space |
| The installer's network check fails | the host has outbound internet through its public address; check the connector security group's egress rule exists |
| Registration rejects the pool | the pool identifier is an IP, not a DNS name |
| CPM later cannot log in to PostgreSQL | the ODBC driver is missing in the 32-bit list: `Get-OdbcDriver -Platform 32-bit` in PowerShell |
