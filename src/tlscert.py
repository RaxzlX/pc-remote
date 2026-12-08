"""
Self-signed TLS certificate generation, pure stdlib.

Builds a small local certificate authority and a server certificate signed by
it, so the phone can trust the CA once and never see a warning again. Written
against DER/X.509 directly rather than shelling out to openssl, which is not
present on a stock Windows box.

The certificates iOS accepts are fussy, so the output deliberately satisfies
Apple's requirements: RSA-2048, SHA-256, under 398 days of validity, and the
host addresses in subjectAltName (iOS ignores commonName entirely).
"""

import base64
import datetime
import hashlib
import os
import secrets

# ── DER encoding ────────────────────────────────────────────────────────

def _len(n):
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _tlv(tag, body):
    return bytes([tag]) + _len(len(body)) + body


def der_int(value):
    if value == 0:
        return _tlv(0x02, b"\x00")
    body = value.to_bytes((value.bit_length() + 7) // 8, "big")
    # DER integers are signed; a leading high bit would read as negative.
    if body[0] & 0x80:
        body = b"\x00" + body
    return _tlv(0x02, body)


def der_bitstring(data, unused=0):
    return _tlv(0x03, bytes([unused]) + data)


def der_octet(data):
    return _tlv(0x04, data)


def der_null():
    return b"\x05\x00"


def der_oid(dotted):
    parts = [int(p) for p in dotted.split(".")]
    body = bytes([parts[0] * 40 + parts[1]])
    for part in parts[2:]:
        if part == 0:
            body += b"\x00"
            continue
        chunk = b""
        while part:
            chunk = bytes([(part & 0x7F) | (0x80 if chunk else 0)]) + chunk
            part >>= 7
        body += chunk
    return _tlv(0x06, body)


def der_seq(*items):
    return _tlv(0x30, b"".join(items))


def der_set(*items):
    return _tlv(0x31, b"".join(items))


def der_utf8(text):
    return _tlv(0x0C, text.encode("utf-8"))


def der_ia5(text):
    return _tlv(0x16, text.encode("ascii"))


def der_utctime(when):
    return _tlv(0x17, when.strftime("%y%m%d%H%M%SZ").encode("ascii"))


def der_ctx(number, body, constructed=True):
    return _tlv(0xA0 | number if constructed else 0x80 | number, body)


# ── RSA ─────────────────────────────────────────────────────────────────

_SMALL_PRIMES = [
    2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67,
    71, 73, 79, 83, 89, 97, 101, 103, 107, 109, 113, 127, 131, 137, 139, 149,
    151, 157, 163, 167, 173, 179, 181, 191, 193, 197, 199, 211, 223, 227, 229,
    233, 239, 241, 251,
]


def _is_probable_prime(n, rounds=24):
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n == p:
            return True
        if n % p == 0:
            return False

    d = n - 1
    r = 0
    while d % 2 == 0:
        d //= 2
        r += 1

    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(r - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _gen_prime(bits):
    while True:
        # Force the top two bits so p*q reliably lands on the target size.
        candidate = secrets.randbits(bits) | (3 << (bits - 2)) | 1
        if _is_probable_prime(candidate):
            return candidate


def generate_rsa_key(bits=2048):
    """Return an RSA private key as a dict of the CRT parameters."""
    e = 65537
    half = bits // 2
    while True:
        p = _gen_prime(half)
        q = _gen_prime(half)
        if p == q:
            continue
        n = p * q
        if n.bit_length() != bits:
            continue
        phi = (p - 1) * (q - 1)
        try:
            d = pow(e, -1, phi)
        except ValueError:
            continue
        return {
            "n": n, "e": e, "d": d, "p": p, "q": q,
            "dp": d % (p - 1), "dq": d % (q - 1), "qinv": pow(q, -1, p),
            "bits": bits,
        }


OID_RSA = "1.2.840.113549.1.1.1"
OID_SHA256_RSA = "1.2.840.113549.1.1.11"
OID_SHA256 = "2.16.840.1.101.3.4.2.1"


def _alg_sha256_rsa():
    return der_seq(der_oid(OID_SHA256_RSA), der_null())


def public_key_info(key):
    """SubjectPublicKeyInfo for an RSA key."""
    rsa_pub = der_seq(der_int(key["n"]), der_int(key["e"]))
    return der_seq(der_seq(der_oid(OID_RSA), der_null()),
                   der_bitstring(rsa_pub))


def sign_sha256(key, data):
    """PKCS#1 v1.5 signature over SHA-256(data)."""
    digest = hashlib.sha256(data).digest()
    digest_info = der_seq(der_seq(der_oid(OID_SHA256), der_null()),
                          der_octet(digest))

    k = (key["n"].bit_length() + 7) // 8
    padding = b"\xff" * (k - len(digest_info) - 3)
    block = b"\x00\x01" + padding + b"\x00" + digest_info

    m = int.from_bytes(block, "big")
    s = pow(m, key["d"], key["n"])
    return s.to_bytes(k, "big")


def private_key_pem(key):
    """PKCS#1 RSAPrivateKey, which OpenSSL reads directly."""
    der = der_seq(
        der_int(0), der_int(key["n"]), der_int(key["e"]), der_int(key["d"]),
        der_int(key["p"]), der_int(key["q"]), der_int(key["dp"]),
        der_int(key["dq"]), der_int(key["qinv"]),
    )
    return _pem(der, "RSA PRIVATE KEY")


def _pem(der, label):
    b64 = base64.b64encode(der).decode("ascii")
    lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return ("-----BEGIN %s-----\n%s\n-----END %s-----\n"
            % (label, "\n".join(lines), label))


def cert_pem(der):
    return _pem(der, "CERTIFICATE")


# ── X.509 ───────────────────────────────────────────────────────────────

OID_CN = "2.5.4.3"
OID_O = "2.5.4.10"
EXT_BASIC = "2.5.29.19"
EXT_KEYUSAGE = "2.5.29.15"
EXT_EKU = "2.5.29.37"
EXT_SAN = "2.5.29.17"
EXT_SKI = "2.5.29.14"
EXT_AKI = "2.5.29.35"
OID_SERVER_AUTH = "1.3.6.1.5.5.7.3.1"


def _name(common_name, org="PC Remote"):
    return der_seq(
        der_set(der_seq(der_oid(OID_O), der_utf8(org))),
        der_set(der_seq(der_oid(OID_CN), der_utf8(common_name))),
    )


def _extension(oid, body, critical=False):
    items = [der_oid(oid)]
    if critical:
        items.append(b"\x01\x01\xff")     # BOOLEAN TRUE
    items.append(der_octet(body))
    return der_seq(*items)


def _san(ips, hostnames):
    entries = []
    for host in hostnames:
        entries.append(_tlv(0x82, host.encode("ascii")))       # dNSName
    for ip in ips:
        octets = bytes(int(o) for o in ip.split("."))
        entries.append(_tlv(0x87, octets))                     # iPAddress
    return der_seq(*entries)


def _key_id(key):
    rsa_pub = der_seq(der_int(key["n"]), der_int(key["e"]))
    return hashlib.sha1(rsa_pub).digest()


def build_certificate(subject_key, subject_name, issuer_key, issuer_name,
                      is_ca=False, ips=(), hostnames=(), days=397):
    """Create a DER certificate, self-signed when issuer_key is subject_key."""
    now = datetime.datetime.now(datetime.timezone.utc)
    # Backdate slightly so a phone with a skewed clock still accepts it.
    not_before = now - datetime.timedelta(hours=6)
    not_after = now + datetime.timedelta(days=days)

    extensions = []
    if is_ca:
        extensions.append(_extension(EXT_BASIC, der_seq(b"\x01\x01\xff"),
                                     critical=True))
        # keyCertSign (bit 5) + cRLSign (bit 6), one trailing bit unused.
        extensions.append(_extension(EXT_KEYUSAGE,
                                     der_bitstring(b"\x06", 1), critical=True))
    else:
        extensions.append(_extension(EXT_BASIC, der_seq(), critical=True))
        # digitalSignature (bit 0) + keyEncipherment (bit 2), 5 bits unused.
        extensions.append(_extension(EXT_KEYUSAGE,
                                     der_bitstring(b"\xa0", 5), critical=True))
        extensions.append(_extension(EXT_EKU, der_seq(der_oid(OID_SERVER_AUTH))))
        if ips or hostnames:
            extensions.append(_extension(EXT_SAN, _san(ips, hostnames)))

    extensions.append(_extension(EXT_SKI, der_octet(_key_id(subject_key))))
    extensions.append(_extension(
        EXT_AKI, der_seq(_tlv(0x80, _key_id(issuer_key)))))

    tbs = der_seq(
        der_ctx(0, der_int(2)),                       # v3
        der_int(secrets.randbits(120) | 1),           # positive serial
        _alg_sha256_rsa(),
        issuer_name,
        der_seq(der_utctime(not_before), der_utctime(not_after)),
        subject_name,
        public_key_info(subject_key),
        der_ctx(3, der_seq(*extensions)),
    )

    signature = sign_sha256(issuer_key, tbs)
    return der_seq(tbs, _alg_sha256_rsa(), der_bitstring(signature))


# ── Bundle management ───────────────────────────────────────────────────

class CertBundle:
    """CA + server certificate on disk, regenerated when the LAN IP moves."""

    def __init__(self, directory):
        self.dir = directory
        os.makedirs(directory, exist_ok=True)
        self.ca_key_path = os.path.join(directory, "ca-key.pem")
        self.ca_cert_path = os.path.join(directory, "ca-cert.pem")
        self.ca_der_path = os.path.join(directory, "ca-cert.der")
        self.srv_key_path = os.path.join(directory, "server-key.pem")
        self.srv_cert_path = os.path.join(directory, "server-cert.pem")
        self.hosts_path = os.path.join(directory, "hosts.txt")

    def _current_hosts(self):
        try:
            with open(self.hosts_path, "r", encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return None

    def ensure(self, ips, hostnames=("localhost",), on_progress=None):
        """
        Make sure a usable pair exists for these addresses.

        Returns (cert_path, key_path, regenerated).
        """
        wanted = ",".join(sorted(set(ips)) + sorted(set(hostnames)))
        have_all = all(os.path.exists(p) for p in
                       (self.ca_key_path, self.ca_cert_path,
                        self.srv_key_path, self.srv_cert_path))

        if have_all and self._current_hosts() == wanted:
            return self.srv_cert_path, self.srv_key_path, False

        say = on_progress or (lambda _m: None)

        if os.path.exists(self.ca_key_path) and os.path.exists(self.ca_der_path):
            say("Reusing the existing local authority…")
            ca_key = load_private_key_pem(open(self.ca_key_path).read())
            with open(self.ca_der_path, "rb") as fh:
                ca_der = fh.read()
        else:
            say("Creating a local certificate authority (one time, ~10s)…")
            ca_key = generate_rsa_key(2048)
            ca_name = _name("PC Remote Local CA")
            ca_der = build_certificate(ca_key, ca_name, ca_key, ca_name,
                                       is_ca=True, days=3650)
            _write(self.ca_key_path, private_key_pem(ca_key))
            _write(self.ca_cert_path, cert_pem(ca_der))
            _write(self.ca_der_path, ca_der, binary=True)

        say("Issuing the server certificate…")
        srv_key = generate_rsa_key(2048)
        srv_der = build_certificate(
            srv_key, _name(ips[0] if ips else "localhost"),
            ca_key, _name("PC Remote Local CA"),
            is_ca=False, ips=ips, hostnames=hostnames)

        _write(self.srv_key_path, private_key_pem(srv_key))
        # Ship the CA alongside the leaf so clients can build the chain.
        _write(self.srv_cert_path, cert_pem(srv_der) + cert_pem(ca_der))
        _write(self.hosts_path, wanted)

        say("Certificate ready.")
        return self.srv_cert_path, self.srv_key_path, True

    def ca_der(self):
        with open(self.ca_der_path, "rb") as fh:
            return fh.read()

    def mobileconfig(self):
        """An iOS configuration profile that installs the CA certificate."""
        payload = base64.b64encode(self.ca_der()).decode("ascii")
        wrapped = "\n".join(payload[i:i + 60] for i in range(0, len(payload), 60))
        uuid_a = _stable_uuid(self.ca_der() + b"profile")
        uuid_b = _stable_uuid(self.ca_der() + b"payload")
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" \
"http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>PayloadContent</key>
  <array>
    <dict>
      <key>PayloadCertificateFileName</key><string>pcremote-ca.cer</string>
      <key>PayloadContent</key>
      <data>
{wrapped}
      </data>
      <key>PayloadDescription</key>
      <string>Lets this iPhone trust your PC Remote server.</string>
      <key>PayloadDisplayName</key><string>PC Remote Local CA</string>
      <key>PayloadIdentifier</key><string>local.pcremote.ca</string>
      <key>PayloadType</key><string>com.apple.security.root</string>
      <key>PayloadUUID</key><string>{uuid_b}</string>
      <key>PayloadVersion</key><integer>1</integer>
    </dict>
  </array>
  <key>PayloadDisplayName</key><string>PC Remote Certificate</string>
  <key>PayloadDescription</key>
  <string>Trust certificate for your PC Remote server.</string>
  <key>PayloadIdentifier</key><string>local.pcremote.profile</string>
  <key>PayloadRemovalDisallowed</key><false/>
  <key>PayloadType</key><string>Configuration</string>
  <key>PayloadUUID</key><string>{uuid_a}</string>
  <key>PayloadVersion</key><integer>1</integer>
</dict>
</plist>
"""


def _stable_uuid(seed):
    h = hashlib.sha256(seed).hexdigest()
    return "%s-%s-%s-%s-%s" % (h[0:8], h[8:12], h[12:16], h[16:20], h[20:32])


def _write(path, data, binary=False):
    mode = "wb" if binary else "w"
    kwargs = {} if binary else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as fh:
        fh.write(data)


def load_private_key_pem(text):
    """Parse back a PKCS#1 RSAPrivateKey PEM we wrote earlier."""
    body = "".join(line for line in text.splitlines()
                   if "-----" not in line)
    der = base64.b64decode(body)
    values, _ = _parse_seq_of_ints(der)
    _, n, e, d, p, q, dp, dq, qinv = values[:9]
    return {"n": n, "e": e, "d": d, "p": p, "q": q,
            "dp": dp, "dq": dq, "qinv": qinv, "bits": n.bit_length()}


def _parse_seq_of_ints(der):
    if der[0] != 0x30:
        raise ValueError("not a SEQUENCE")
    idx = 1
    length, idx = _parse_len(der, idx)
    end = idx + length
    out = []
    while idx < end:
        tag = der[idx]
        idx += 1
        size, idx = _parse_len(der, idx)
        if tag == 0x02:
            out.append(int.from_bytes(der[idx:idx + size], "big"))
        idx += size
    return out, end


def _parse_len(der, idx):
    first = der[idx]
    idx += 1
    if first < 0x80:
        return first, idx
    count = first & 0x7F
    return int.from_bytes(der[idx:idx + count], "big"), idx + count
