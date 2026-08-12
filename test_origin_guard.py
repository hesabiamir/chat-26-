from ops_runtime import canonical_origin, request_origin_candidates, same_origin_allowed


def test_canonical_origin_normalizes_default_ports_and_path():
    assert canonical_origin('HTTPS://Example.COM:443/app/') == 'https://example.com'
    assert canonical_origin('http://EXAMPLE.com:80/x') == 'http://example.com'
    assert canonical_origin('https://example.com:8443/x') == 'https://example.com:8443'


def test_railway_custom_domain_is_valid_same_origin():
    dynamic = request_origin_candidates(
        host='barsan.example.com',
        scheme='http',  # reverse-proxy hop as seen internally
        forwarded_proto='https',
        forwarded_host='barsan.example.com',
        trust_forwarded=True,
        secure_cookie=True,
    )
    assert 'https://barsan.example.com' in dynamic
    assert same_origin_allowed(
        'https://barsan.example.com',
        None,
        {'https://old-generated-domain.up.railway.app'},
        request_origins=dynamic,
    )


def test_railway_generated_domain_rotation_is_valid_same_origin():
    dynamic = request_origin_candidates(
        host='new-service-production.up.railway.app',
        scheme='http',
        forwarded_proto='https',
        trust_forwarded=True,
        secure_cookie=True,
    )
    assert same_origin_allowed(
        'https://new-service-production.up.railway.app',
        None,
        {'https://old-service-production.up.railway.app'},
        request_origins=dynamic,
    )


def test_referer_fallback_uses_origin_not_full_path():
    assert same_origin_allowed(
        None,
        'https://barsan.example.com/app/chat?x=1',
        {'https://barsan.example.com'},
    )


def test_cross_site_origin_is_still_rejected():
    dynamic = request_origin_candidates(
        host='barsan.example.com',
        scheme='https',
        trust_forwarded=False,
        secure_cookie=True,
    )
    assert not same_origin_allowed(
        'https://evil.example',
        'https://evil.example/attack',
        {'https://barsan.example.com'},
        request_origins=dynamic,
    )


def test_untrusted_forwarded_host_does_not_expand_allowlist():
    dynamic = request_origin_candidates(
        host='barsan.example.com',
        scheme='https',
        forwarded_host='evil.example',
        forwarded_proto='https',
        trust_forwarded=False,
        secure_cookie=True,
    )
    assert 'https://evil.example' not in dynamic
