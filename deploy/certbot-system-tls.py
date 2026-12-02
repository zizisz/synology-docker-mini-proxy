#!/usr/bin/python3
"""Run packaged Certbot with system TLS defaults, without changing installed modules.

On this network, urllib works but urllib3's default TLS profile can encounter EOF
through the existing proxy. Keep normal CA/hostname validation and TLS >= 1.2.
"""
import ssl
import sys
import urllib3.connection
import urllib3.util.ssl_


def system_context(ssl_version=None, cert_reqs=None, options=None, ciphers=None,
                   ssl_minimum_version=None, ssl_maximum_version=None):
    if cert_reqs not in (None, ssl.CERT_REQUIRED):
        raise ValueError('Certificate verification is mandatory')
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if ssl_version == ssl.PROTOCOL_TLSv1_2:
        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
    elif ssl_version not in (None, ssl.PROTOCOL_TLS, ssl.PROTOCOL_TLS_CLIENT):
        raise ValueError('Unsupported TLS protocol')
    if ssl_minimum_version is not None:
        if ssl_minimum_version < ssl.TLSVersion.TLSv1_2:
            raise ValueError('TLS 1.2 or newer is required')
        context.minimum_version = ssl_minimum_version
    if ssl_maximum_version is not None:
        context.maximum_version = ssl_maximum_version
    if options is not None:
        context.options |= options
    if ciphers is not None:
        context.set_ciphers(ciphers)
    return context


if __name__ == '__main__':
    urllib3.connection.create_urllib3_context = system_context
    urllib3.util.ssl_.create_urllib3_context = system_context
    from certbot.main import main
    sys.exit(main(sys.argv[1:]))
