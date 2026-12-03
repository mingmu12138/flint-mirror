# -*- coding: utf-8 -*-
"""自签证书。

为什么必须上 HTTPS：浏览器的 WebCodecs（手机端硬解）只在「安全上下文」里可用，
http://192.168.x.x 这种局域网明文地址不算安全上下文，VideoDecoder 会直接是 undefined。
代价是第一次扫码 Chrome 会拦一次，点「高级 → 继续前往」就永久放行。
"""
from __future__ import annotations

import datetime
import ipaddress
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .config import extra_v4_ips, lan_ip, lan_ipv6


def local_ips() -> list[str]:
    ips = {"127.0.0.1", lan_ip()}
    v6 = lan_ipv6()
    if v6:
        ips.add(v6)                 # 远程走 IPv6 时要对上证书里的地址
    ips.update(extra_v4_ips())      # 装了 Tailscale 的 100.x 段
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    # 过滤掉 169.254.x.x 这种没连上的网段
    return sorted(ip for ip in ips if not ip.startswith("169.254."))


def _make(cert_path: Path, key_path: Path, ips: list[str]) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "远镜")])

    san = [x509.DNSName("localhost")]
    for ip in ips:
        san.append(x509.IPAddress(ipaddress.ip_address(ip)))

    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=397))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )


def ensure_cert(cert_dir: Path) -> tuple[Path, Path]:
    """有就用，缺了 / 换了 IP / 快到期就重签。

    到期这条必须查：Chrome 对过期证书不给「继续访问」的按钮，
    到那天就是彻底连不上，比 IP 变了更隐蔽。
    """
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "cert.pem"
    key_path = cert_dir / "key.pem"
    ips = local_ips()

    if cert_path.exists() and key_path.exists():
        try:
            old = x509.load_pem_x509_certificate(cert_path.read_bytes())
            san = old.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            covered = {str(v) for v in san.get_values_for_type(x509.IPAddress)}
            expires = old.not_valid_after_utc
            soon = datetime.timedelta(days=30)
            if set(ips).issubset(covered) and expires - datetime.datetime.now(
                datetime.timezone.utc
            ) > soon:
                return cert_path, key_path
        except Exception:
            pass

    _make(cert_path, key_path, ips)
    return cert_path, key_path
