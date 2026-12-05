# Windows download review

Reviewed on 25 November 2026 following a teammate's Microsoft Defender alert for `Trojan:Script/Phonzy.B!ml`.

The screenshot identifies `outputs/Ontario REZ Screening Map.html` inside the downloaded ZIP. Its alert is dated 19 November. The local ZIP was recreated on 25 November, so a comparison with the teammate's archive is still pending.

## Findings

The current generated HTML matches a fresh project rebuild byte for byte. A source review found the expected Leaflet library, Folium setup, map interface code and embedded map data. It found no malicious execution in the reviewed files. The local Leaflet 1.9.3 code matches the integrity-verified npm release after the terminal source-map comment is omitted.

The HTML contains five inline script blocks. Approximately 13 MB is an `application/json` catalogue with public geometry and image data. Embedded images and fonts have the expected PNG, GIF and WOFF2 signatures. The large embedded data, base64 assets and minified inline library are possible heuristic factors. The exact Defender trigger is unconfirmed.

The ZIP's 120 normal files match the current project. Its remaining entries are directories and macOS metadata. Archive checks passed for CRC integrity and entry paths. The reviewed Windows launchers call installed Python and the supported builder or local viewer. The viewer binds to loopback and serves the generated outputs.

These findings support a possible false positive. Windows Defender's classification remains unverified because its Windows scanner is unavailable in this review environment.

## Reviewed file hashes

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `outputs/Ontario REZ Screening Map.html` | 13,517,165 | `b53832f53d54025959da043c559a008184f6357c4f3cc0ea6248cd48465a5a34` |
| `../Ontario REZ Screening Map.zip` | 10,201,985 | `7904604bdc0f0baac64439fa7f1a2d4e7052eaa41ed14cb984eed13689d02ef6` |
| `assets/vendor/leaflet.js` | 146,680 | `34edd5e958eb754a467356cdbc26643e6dcdb7bc7a59adc7564ad0a0a4351976` |

The ZIP hash applies to the archive inspected during this review. Adding documentation or recreating the archive produces a different ZIP hash. The HTML hash identifies the reviewed generated map independently of ZIP packaging.

## Outstanding verification

Compare the teammate's actual ZIP or HTML hash with the values above, then rescan that exact copy with current Windows Defender security intelligence. The review stayed local at the user's request. Its result is a source and package audit, with Windows antivirus clearance pending.

Microsoft provides a generic description for this detection and a process for reviewing incorrectly detected software. [Microsoft threat description](https://www.microsoft.com/en-us/wdsi/threats/malware-encyclopedia-description?Name=Trojan%3AScript%2FPhonzy.B%21ml) · [Microsoft software developer guidance](https://learn.microsoft.com/en-us/defender-xdr/developer-faq)
