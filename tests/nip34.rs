// This is an address check in a signed napplet, not a Git client.
use lava89_core::napplet::Manifest;
use lava89_protocol::{
    AddressPointer, EventTemplate, encode_naddr, finalize_event, parse_secret_key_hex,
};

#[test]
fn napplet_source_retains_only_repository_addresses() -> Result<(), String> {
    let fixture = parse_secret_key_hex(&"01".repeat(32)).ok_or("invalid fixture")?;
    for kind in [30617, 30023] {
        let address = encode_naddr(&AddressPointer {
            identifier: "fixture".into(),
            pubkey: "22".repeat(32),
            kind,
            relays: None,
        })
        .map_err(|error| format!("{error:?}"))?;
        let source = format!("nostr://{address}");
        let event = EventTemplate {
            pubkey: None,
            created_at: 1_700_000_000,
            kind: 5129,
            tags: vec![
                vec!["x".into(), "ab".repeat(32)],
                vec!["source".into(), source.clone()],
            ],
            content: "Source tag fixture".into(),
        };
        let signed = finalize_event(&event, &fixture).map_err(|error| format!("{error:?}"))?;
        let manifest = Manifest::verify(&signed).map_err(|error| format!("{error:?}"))?;
        assert_eq!(manifest.source, (kind == 30617).then_some(source));
    }
    Ok(())
}
