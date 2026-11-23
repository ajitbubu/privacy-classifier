# SharePoint Server (on-premises) sources

A scheduled job can scan a document library on your own SharePoint farm with
`source: {kind: spserver}` (gap T64). It reads through the farm's REST API (`/_api/web`), so it
works with SharePoint Server 2013, 2016, 2019 and Subscription Edition, with no internet
access. Each file is an asset, as in a folder job: unchanged files (ETag and size) are skipped.

Tested against a local fake of the REST API that signs in with real NTLM (pyspnego), over http
and over https with a certificate from a throwaway CA. Not yet run against a real farm (T58).

## What you need

- **The `spserver` extra** (requests-ntlm, ISC, on pyspnego, MIT): `pip install -e ".[spserver]"`,
  or the image built with `--build-arg EXTRAS="gliner2 postgres spserver"`.
- **A service account** (a domain account) with **Read** on the library (the site's Visitors
  group, or a permission level with Read only), and nothing more. The scanner never writes.
- **NTLM** allowed on the web application. That is the default with Windows authentication.
  Kerberos-only farms (NTLM turned off) are not supported.
- **https.** NTLM sends a response an attacker could relay or crack, so the scanner never sends
  it over plain http.
  - The farm's certificate must be signed by an authority this machine trusts, or name your
    CA's bundle with `tls_ca`.
  - `tls_verify: false` (in the web UI, TLS "Encrypted, certificate not checked") turns the
    check off, for a self-signed certificate on a network you control.
- **The password** in a file only the scanner's user can read, mounted as a secret, or saved in
  the web UI (typed, or a secret on the server).

## The job file

```yaml
version: 1
name: hr-library
source:
  kind: spserver
  site_url: https://sp.corp.example/sites/HR
  username: 'CORP\svc-scan'              # or svc-scan@corp.example
  password_secret: /run/secrets/spserver-password
  library: Shared Documents              # as in the library's address, not its title
  folder: ""                             # a folder in it, or "" for all of it
  include: ["**"]
  exclude: ["Archive/**"]
  # tls_ca: /run/secrets/corp-ca.pem
interval_minutes: 1440
```

Then `privacy-scan sources test --job hr-library.yaml`. It lists the files and reads one.

In the web UI: Sources, SharePoint Server (on-premises), Set up.

## How it reads

- **Every folder** of the library is read. The library's own `Forms` folder (its views and
  templates) is not, and nothing outside the library is.
- **No redirect is followed**, and the environment's proxy, `.netrc` and CA settings are
  ignored.
- **A file over the extraction limit** is refused without being downloaded (`file_size_limit`).
- **Throttling** (429/503) waits for Retry-After, up to 5 tries.
- **Names with `#` or `%`** cannot be addressed through `GetFileByServerRelativeUrl`. Such a
  file fails as `asset_vanished` and is listed in the run's failures.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `spserver_endpoint_not_https` | `site_url` is not https | Use the site's https address |
| `spserver_extra_missing` | The `spserver` extra is not installed | Install it, or use the image built with it |
| `spserver_secret_unreadable` | The password file is missing or unreadable | Mount the secret; check its owner |
| `spserver_tls_failed` | The certificate is not trusted, or does not name the host | Name the CA with `tls_ca`; check the host name in `site_url` |
| `spserver_auth_failed` | Wrong user or password, the account is locked, or NTLM is turned off | Check the account; sign in to the site as it once |
| `spserver_access_denied` | The account cannot read the library | Give it Read on the library |
| `spserver_library_missing` | No library by that name in the site | Use the name in the library's address (`Shared Documents`) |
| `spserver_folder_missing` | The job's `folder` is not in the library | Check the folder path |
| `spserver_unreachable` | No route to the farm (DNS, firewall) | Check `site_url` and the network |
| `spserver_throttled`, `spserver_list_failed` | The farm stayed busy, or answered the listing with another error | Run again, less often |

Errors never carry the password, file names or paths.
