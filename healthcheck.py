"""Local liveness probe; does not need or expose access credentials."""
import http.client
import json
import os
import sys
import ssl


def main():
    port = int(os.environ.get('PORT', '5080'))
    cert = os.environ.get('TLS_CERT_FILE')
    if cert:
        # Keep the system roots for public fullchain certificates, and also
        # trust the explicitly configured certificate for isolated self-signed tests.
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=cert)
        # Loopback probe verifies against the configured certificate; its public
        # hostname need not be 127.0.0.1. External client verification is unchanged.
        context.check_hostname = False
        connection = http.client.HTTPSConnection('127.0.0.1', port, timeout=3, context=context)
    else:
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        connection.request('GET', '/healthz')
        response = connection.getresponse()
        body = response.read(1024)
        return 0 if response.status == 200 and json.loads(body).get('status') == 'ok' else 1
    except (OSError, ValueError, http.client.HTTPException):
        return 1
    finally:
        connection.close()


if __name__ == '__main__':
    sys.exit(main())
