"""The certificates behind remote control's HTTPS (#1, DECISIONS 2026-12-02).

A phone's browser installs a PWA only from a page whose certificate it trusts,
and a remote-control token must not cross the Wi-Fi in the clear. Bridge is
offline, so no public certificate authority can vouch for a computer on a
local network. Instead each installation makes its own:

* **A local CA**, made once and kept in ``<data>/remote/``. A person installs
  its certificate once on each phone. It carries critical X.509 **name
  constraints**: it may vouch only for private-network IPv4 addresses,
  ``localhost`` and names under ``.local``. A phone that trusts it therefore
  trusts nothing on the public internet because of it, even if the key leaked.
  On Windows its private key is DPAPI-wrapped, like Bridge's other secrets; on
  other platforms it is a file readable only by its owner.
* **A server certificate**, made fresh each time remote control starts, for
  the addresses this computer has *now* (a laptop's address changes between
  networks). It lives 30 days, well under the 398 days iOS accepts.

Nothing here touches the network: the addresses come from the operating
system's own interface list.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import ipaddress
import os
import socket
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .secret_store import SecretStoreError, dpapi_protect, dpapi_unprotect

CA_COMMON_NAME = "Bridge remote control (this computer only)"
CA_VALID_DAYS = 3650
SERVER_VALID_DAYS = 30

#: Everything the CA may vouch for. RFC 1918, loopback and link-local IPv4,
#: and the two local-only DNS spaces. Nothing public.
PERMITTED_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
)
PERMITTED_DNS = ("local", "localhost")

_KEY_WRAP_PREFIX = "dpapi:"


@dataclass(frozen=True)
class ServerCertificate:
    cert_pem: bytes
    key_pem: bytes
    addresses: tuple[str, ...]
    names: tuple[str, ...]


def is_permitted_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.version == 4 and any(ip in net for net in PERMITTED_NETWORKS)


def local_addresses() -> list[str]:
    """This computer's private IPv4 addresses, best first. The first entry is
    the one a default route would use (a UDP "connect" sends nothing; it only
    asks the OS which interface it would pick), then every other address the
    host name resolves to. Loopback is left out: a phone cannot reach it."""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            found.append(probe.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(str(info[4][0]))
    except OSError:
        pass
    result: list[str] = []
    for address in found:
        if address in result or not is_permitted_address(address):
            continue
        if ipaddress.ip_address(address).is_loopback:
            continue
        result.append(address)
    return result


def host_names() -> list[str]:
    """The DNS names the server certificate carries: ``localhost`` and, when
    the computer's name is a valid label, ``<name>.local`` (mDNS)."""
    names = ["localhost"]
    label = socket.gethostname().split(".")[0].strip().lower()
    if label and all(ch.isalnum() or ch == "-" for ch in label) and not label.startswith("-"):
        names.append(f"{label}.local")
    return names


def fingerprint(cert_pem: bytes) -> str:
    """SHA-256 of the certificate's DER, as the colon-separated hex a phone's
    certificate screen shows, so a person can compare the two by eye."""
    der = x509.load_pem_x509_certificate(cert_pem).public_bytes(serialization.Encoding.DER)
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _wrap_key(key_pem: bytes) -> bytes:
    if os.name == "nt":
        return (_KEY_WRAP_PREFIX + dpapi_protect(key_pem.decode("ascii"))).encode("ascii")
    return key_pem


def _unwrap_key(stored: bytes) -> bytes:
    text = stored.decode("ascii").strip()
    if text.startswith(_KEY_WRAP_PREFIX):
        return dpapi_unprotect(text[len(_KEY_WRAP_PREFIX):]).encode("ascii")
    return stored


def _private_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    try:
        os.chmod(path, 0o600)
    except (OSError, NotImplementedError):
        pass


class LocalAuthority:
    """The CA in ``folder`` (``ca.crt`` and ``ca.key``), made on first use."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.cert_path = self.folder / "ca.crt"
        self.key_path = self.folder / "ca.key"

    def exists(self) -> bool:
        return self.cert_path.is_file() and self.key_path.is_file()

    def ensure(self) -> None:
        if self.exists():
            try:
                self._load()
                return
            except (ValueError, OSError, SecretStoreError):
                # A key this Windows account cannot unwrap (the folder was
                # copied from another account or machine): a new CA, which
                # each phone has to install again. Nothing else depends on it.
                pass
        self._create()

    def cert_pem(self) -> bytes:
        self.ensure()
        return self.cert_path.read_bytes()

    def fingerprint(self) -> str:
        return fingerprint(self.cert_pem())

    def _load(self) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
        cert = x509.load_pem_x509_certificate(self.cert_path.read_bytes())
        key = serialization.load_pem_private_key(_unwrap_key(self.key_path.read_bytes()), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise ValueError("unexpected CA key type")
        return cert, key

    def _create(self) -> None:
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, f"{CA_COMMON_NAME} {socket.gethostname()}"[:64]),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Bridge"),
        ])
        now = _now()
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - _dt.timedelta(minutes=5))
            .not_valid_after(now + _dt.timedelta(days=CA_VALID_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=False, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False,
            ), critical=True)
            .add_extension(x509.NameConstraints(
                permitted_subtrees=[
                    *(x509.IPAddress(net) for net in PERMITTED_NETWORKS),
                    *(x509.DNSName(dns) for dns in PERMITTED_DNS),
                ],
                excluded_subtrees=None,
            ), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256())
        )
        key_pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        )
        _private_write(self.key_path, _wrap_key(key_pem))
        self.cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    def issue_server(self, addresses: list[str] | None = None, names: list[str] | None = None) -> ServerCertificate:
        """A server certificate for ``addresses`` (default: this computer's
        private addresses, plus 127.0.0.1) and ``names``. An address outside
        the CA's constraints is dropped rather than signed: a browser would
        refuse the whole certificate over it."""
        self.ensure()
        ca_cert, ca_key = self._load()
        wanted = list(addresses if addresses is not None else local_addresses())
        if "127.0.0.1" not in wanted:
            wanted.append("127.0.0.1")
        ips = tuple(a for a in dict.fromkeys(wanted) if is_permitted_address(a))
        dns = tuple(dict.fromkeys(names if names is not None else host_names()))
        key = ec.generate_private_key(ec.SECP256R1())
        now = _now()
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Bridge")]))
            .issuer_name(ca_cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - _dt.timedelta(minutes=5))
            .not_valid_after(now + _dt.timedelta(days=SERVER_VALID_DAYS))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                encipher_only=False, decipher_only=False,
            ), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([
                *(x509.DNSName(n) for n in dns),
                *(x509.IPAddress(ipaddress.ip_address(a)) for a in ips),
            ]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256())
        )
        return ServerCertificate(
            cert_pem=cert.public_bytes(serialization.Encoding.PEM) + ca_cert.public_bytes(serialization.Encoding.PEM),
            key_pem=key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
            ),
            addresses=ips,
            names=dns,
        )
