"""A small identity provider for tests: it answers a real AuthnRequest with a really signed response."""

import base64
import datetime as dt
import functools
import uuid
import zlib
from urllib.parse import parse_qs, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree
from onelogin.saml2.constants import OneLogin_Saml2_Constants as Constants
from onelogin.saml2.utils import OneLogin_Saml2_Utils

ISSUER = "https://idp.example.com"
SSO_URL = "https://idp.example.com/sso"


@functools.cache
def key_and_cert(name: str) -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )
    return pem.decode(), cert.public_bytes(serialization.Encoding.PEM).decode()


def relay_state(auth_url: str) -> str:
    return parse_qs(urlsplit(auth_url).query)["RelayState"][0]


def respond(
    auth_url: str,
    email: str,
    signed_by: str = "idp",
    minutes: int = 5,
    sign: str = "assertion",
    sha1: bool = False,
    unsolicited: bool = False,
    **changes: str,
) -> str:
    """
    The base64 SAMLResponse an IdP posts for this AuthnRequest. `changes` replaces acs, audience or
    request_id; `unsolicited` leaves the request out of the assertion, as a sign-in started at the IdP does.
    """
    deflated = base64.b64decode(parse_qs(urlsplit(auth_url).query)["SAMLRequest"][0])
    request = etree.fromstring(zlib.decompress(deflated, -15))
    acs = changes.get("acs", request.get("AssertionConsumerServiceURL"))
    audience = changes.get("audience", request.findtext("{urn:oasis:names:tc:SAML:2.0:assertion}Issuer"))
    request_id = changes.get("request_id", request.get("ID"))
    now = dt.datetime.now(dt.timezone.utc)

    def at(offset: int) -> str:
        return (now + dt.timedelta(minutes=offset)).strftime("%Y-%m-%dT%H:%M:%SZ")

    answers = "" if unsolicited else f' InResponseTo="{request_id}"'
    assertion = f"""<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_{uuid.uuid4().hex}" Version="2.0" IssueInstant="{at(0)}"><saml:Issuer>{ISSUER}</saml:Issuer><saml:Subject><saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">{email}</saml:NameID><saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer"><saml:SubjectConfirmationData NotOnOrAfter="{at(minutes)}" Recipient="{acs}"{answers}/></saml:SubjectConfirmation></saml:Subject><saml:Conditions NotBefore="{at(-20)}" NotOnOrAfter="{at(minutes)}"><saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction></saml:Conditions><saml:AuthnStatement AuthnInstant="{at(0)}" SessionIndex="s1"><saml:AuthnContext><saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:Password</saml:AuthnContextClassRef></saml:AuthnContext></saml:AuthnStatement><saml:AttributeStatement><saml:Attribute Name="email"><saml:AttributeValue>{email}</saml:AttributeValue></saml:Attribute></saml:AttributeStatement></saml:Assertion>"""  # noqa: E501
    algorithms = (Constants.RSA_SHA1, Constants.SHA1) if sha1 else (Constants.RSA_SHA256, Constants.SHA256)

    def add_signature(xml: str) -> str:
        signed = OneLogin_Saml2_Utils.add_sign(xml, *key_and_cert(signed_by), False, *algorithms)
        return signed.decode() if isinstance(signed, bytes) else signed

    if sign == "assertion":
        assertion = add_signature(assertion)
    response = f"""<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_{uuid.uuid4().hex}" Version="2.0" IssueInstant="{at(0)}" Destination="{acs}" InResponseTo="{request_id}"><saml:Issuer>{ISSUER}</saml:Issuer><samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>{assertion}</samlp:Response>"""  # noqa: E501
    if sign == "envelope":
        response = add_signature(response)
    return base64.b64encode(response.encode()).decode()


def wrap(saml_response: str, email: str) -> str:
    """Signature wrapping: a forged, unsigned assertion put in front of the signed one."""
    xml = base64.b64decode(saml_response).decode()
    start, end = xml.index("<saml:Assertion"), xml.index("</saml:Assertion>") + len("</saml:Assertion>")
    signed = etree.fromstring(xml).find(f"{{{Constants.NS_SAML}}}Assertion")
    forged = etree.fromstring(etree.tostring(signed))
    forged.remove(forged.find(f"{{{Constants.NS_DS}}}Signature"))
    forged.set("ID", "_forged")
    for node in (
        *forged.iter(f"{{{Constants.NS_SAML}}}NameID"),
        *forged.iter(f"{{{Constants.NS_SAML}}}AttributeValue"),
    ):
        node.text = email
    return base64.b64encode(
        (xml[:start] + etree.tostring(forged).decode() + xml[start:end] + xml[end:]).encode()
    ).decode()
