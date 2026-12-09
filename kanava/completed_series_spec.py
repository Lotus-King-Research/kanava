"""The three reviewed, owner-local import snapshots; no mutable branch authorities."""

POLICY_REV = "882454cb2576d0b2529296bd7a3a7c87371ab4cf"
POLICY_PATHS = [
    "AGENTS.md",
    "DECISIONS.md",
    "FORMAT.md",
    "PROJECT-STATUS.md",
    "translations/HANDOFF.md",
    "guidelines/tibetan_translation_standard_v2.md",
    "glossary/expanded_tibetan_english_glossary.csv",
]
SPECS = {
    "tashi-v1": {
        "repo": "Bkra-Shis-Mdzes-Ldan",
        "title": "The Great Tantra Endowed with Auspicious Beauty",
        "revision": "663087289424f144d8966e5362635c72ed30c80c",
        "counts": [117, 539, 80],
        "golden": "diplomatic/golden/complete/edition.json",
        "plan": "paired/SOURCE-MAP.json",
        "coverage": "diplomatic/golden/complete/COVERAGE.json",
        "notes": "translations/notes.json",
        "note_document": "translations/ENDNOTES.md",
        "source_layers": "diplomatic/golden/complete/edition.json",
        "supplements": "diplomatic/golden/complete/SOURCE-LAYERS.md",
        "roots": ["paired/", "translations/", "diplomatic/golden/"],
    },
    "pearls-v1": {
        "repo": "Mu-Tig-Phreng-Ba",
        "title": "The String of Precious Pearls",
        "revision": "8d5b83a90b69309f4e4a635febc1d7583d6e274b",
        "counts": [674, 2053, 2597],
        "golden": "golden/reading.json",
        "plan": "translations/machine.json",
        "coverage": "translations/coverage.json",
        "notes": "translations/machine.json",
        "note_document": "paired/translation.md",
        "source_layers": "golden/reading.json",
        "supplements": "golden/reading.md",
        "roots": ["paired/", "translations/", "golden/"],
    },
    "root-v1": {
        "repo": "Dra-Thal-Gyur",
        "title": "Dra Thal Gyur",
        "revision": "5479e9727f16d4bd0c2a593e29ce4373f0a6494a",
        "counts": [2667, 5484, 529],
        "golden": "diplomatic/root-tantra-v1/release/reading.json",
        "plan": "paired/MANIFEST.json",
        "coverage": "translations/2026-10-01-golden-aligned/COVERAGE.json",
        "notes": "translations/2026-10-01-golden-aligned/edition.json",
        "note_document": "paired/translation.md",
        "source_layers": "translations/2026-10-01-golden-aligned/SOURCE-ANNOTATIONS.json",
        "supplements": "diplomatic/root-tantra-v1/release/reading.json",
        "roots": [
            "paired/",
            "translations/2026-10-01-golden-aligned/",
            "translations/2026-09-26-full-draft/golden-review/",
            "diplomatic/root-tantra-v1/release/",
        ],
    },
}
COMMON_FILES = ["AGENTS.md", "DECISIONS.md", "PROJECT-STATUS.md", "translations/HANDOFF.md"]
DTG_LEGACY = "translations/2026-09-26-full-draft/REVIEW-NOTES.md"
DTG_UPDATES = "translations/2026-10-01-golden-aligned/LEGACY-NOTES.md"
DTG_EXTRA = [
    DTG_LEGACY,
    "translations/2026-09-26-full-draft/SCAN-ONLY.md",
    "translations/2026-09-26-full-draft/PROPOSED-GLOSSARY.csv",
    "translations/2026-09-26-full-draft/PROPOSED-USAGES.csv",
    "translations/2026-09-26-full-draft/USAGE.csv",
    "translations/2026-09-26-full-draft/USAGE-README.md",
]

# SHA-256 of original git-show blobs, never derived canonical documents.
PINNED_FILES = {
    "tashi-v1": {
        "AGENTS.md": "2532b82a0464e31e50c624b7a6d0c102992c91fd48bb331f983b0140b58ac16e",
        "DECISIONS.md": "48a3a4519ea2fe3790e08bbda1c6393413865a4c4f122e637413ba9fe32d3cb6",
        "PROJECT-STATUS.md": "0e05b0a16c7080c58b37f72105ed6c1e91e58fa1012b4dda045e8aa8c0392efa",
        "diplomatic/golden/complete/COVERAGE.json": (
            "e2bfcb0a907ef8015aa692d343e811dd15263d874127383e27445904454a35f7"
        ),
        "diplomatic/golden/complete/SOURCE-LAYERS.md": (
            "12caca3c8f0cf567e69923a543f5f24f6f87e99ad4c6ab630211aa83ab59e40f"
        ),
        "diplomatic/golden/complete/edition.json": (
            "43a2acd4c2595701babeb5060345172887e11cd802a31e413f49657641ba0239"
        ),
        "paired/SOURCE-MAP.json": "53768527c92ca7014ab1c26ccf5b19272f449b8d19e2725b4588492d17c3281b",
        "paired/source.md": "b2856c0c9d447e918cb8693b40a7a9ce9e889017a93b382a987b586bbdc3d75c",
        "paired/translation.md": "12d08de950d28d1e17923b5e5f19bf7308ef33ae0dc5d781e67dd3df89911a99",
        "translations/ENDNOTES.md": "c68670436e1d1508207ceeae356b5d920ecb9afd955e9525a7380e4f25f2f852",
        "translations/HANDOFF.md": "4d9b1372bcd37d4319ea5c3def4e8bdf5880c4b08e2d288baec9ca2f4816c1e4",
        "translations/notes.json": "bf5d84394473e8fcfd13dcee093ac17b07d2abcb43f181bb997a1dac8e91cb2e",
    },
    "pearls-v1": {
        "AGENTS.md": "2532b82a0464e31e50c624b7a6d0c102992c91fd48bb331f983b0140b58ac16e",
        "DECISIONS.md": "2e4adf3a4189c405e7e30a6c730509bcf270424036432e5ceffc00531b07a195",
        "PROJECT-STATUS.md": "d34e36f02832892bb65087c1e1baad5f4c436c1daf661886d9083d9e57ece308",
        "golden/reading.json": "dc371e71f4eb0fa842963eebf3ebb0bb7c60e9623a038cf1cdcd3339855be2c1",
        "golden/reading.md": "75fc6f052921f547e30fabb19e4fb4cc2db232c67c5e04a3449855ea844f7c36",
        "paired/source.md": "1cd1a2c2f4528980314f5ce1a831f7a8d725615c699b2fb6e0e1caf4ed97fb31",
        "paired/translation.md": "ec3dbca6f47f555f508ce46f5e9bad804ab2c7b1b5269e327c26edee656c931e",
        "translations/HANDOFF.md": "ecab88a1eca9ebce04f7ecab84dbaf0d4ce991f575a3ec2a39bf020cc9fd7cb7",
        "translations/chapters/01/adzom-audit.json": (
            "43840afacf7148b21e578708e2e9428fcb02cf301c0102df39ee94e926def63b"
        ),
        "translations/chapters/01/note-map.json": (
            "1c03b01cedde8b4a34223cdb5dc601ecbc8bbbb9a14e8ba6c52788caeb4ce137"
        ),
        "translations/chapters/01/segmentation.json": (
            "7a6621d64310095c717fa0b98ec6c116c7b2e087ee7c867268cb4aaf61474a30"
        ),
        "translations/chapters/01/source.md": (
            "e7125be0f02d53dce2966d6c43ce2058536a18e6f422a371126f5c6c9945c325"
        ),
        "translations/chapters/01/translation.md": (
            "0a218aba875eb65f02d8cca62a63852ab818b0274efedc4b4c09ab22eaff0667"
        ),
        "translations/chapters/02/adzom-audit.json": (
            "6724a93784bb04a7f7a89aec5258adc36865d520cb97402d8473f1760d7981a3"
        ),
        "translations/chapters/02/note-map.json": (
            "a5104e00bd106c4b158422c8060e4490cd39d00c2a4d53f6a9011adb2e7cdadc"
        ),
        "translations/chapters/02/segmentation.json": (
            "1c695911e05bcebe346bf42d4ecdef8b68802efdb4d382d9a6b06ede564af20e"
        ),
        "translations/chapters/02/source.md": (
            "844994a7af4188cd174f2dcd38174b63d85cea0cee8f986df75440beb8d5fda7"
        ),
        "translations/chapters/02/translation.md": (
            "29e034ad2c9b335f76680193732aed325f6883b198fd1a78970e2809ced9a073"
        ),
        "translations/chapters/03/adzom-audit.json": (
            "b6b02c12617cdc3b0923f3f9089da62076f012b78e8a47254f865c2eff25821e"
        ),
        "translations/chapters/03/note-map.json": (
            "5a83a277de24d067731ac6b35524c4797b6ebd4412089d97d529037c9c7822c4"
        ),
        "translations/chapters/03/segmentation.json": (
            "b93735a14fa936cee8ac51d3b550392a147923ab3908ff598d189ccb012df55c"
        ),
        "translations/chapters/03/source.md": (
            "71947f701ddc1bdaccd7b8e3523f12978c0c228fc2547fe67350a609914a1322"
        ),
        "translations/chapters/03/translation.md": (
            "a70bc1ce4d426fb5c2071f94ed2f6c760caadc7d8c97852f2004cdee286e47ca"
        ),
        "translations/chapters/04/adzom-audit.json": (
            "5a44e3d4208245fa90d965b18a4b40c6fb33486f9e57207119446fa487ddc7b5"
        ),
        "translations/chapters/04/note-map.json": (
            "d93866d1177cde43118e2831d82c77a98d291406613eb9b1fb2d497293dac9b1"
        ),
        "translations/chapters/04/segmentation.json": (
            "d3b6a4947d4d62d4885dcd8aff4ea157bb62e3c315b9745f913e1e951a5eb3bc"
        ),
        "translations/chapters/04/source.md": (
            "cfdc715074cddf40e832247aa07cdfae63bbb057463eae74ad262e002fd6ff24"
        ),
        "translations/chapters/04/translation.md": (
            "64833d4674377ea227c1fd11b02a3cdf8a1fea11bb6a84603974b3788403d7e6"
        ),
        "translations/chapters/05/adzom-audit.json": (
            "5d7b5e8098e0a81dea0354516a17165d302614eb56ffa3cb9074a93d7a5b4498"
        ),
        "translations/chapters/05/note-map.json": (
            "59aa2e7c71733bb251d8f1a28de45e80d4ba0dec318de8b77f108abd0da32db2"
        ),
        "translations/chapters/05/segmentation.json": (
            "5489372bbb75cc1af3666b32badb567f53a59f21ef12e3eb4d5b474aeba44fdd"
        ),
        "translations/chapters/05/source.md": (
            "0c574b76b678a3b129dfd584bfd3ad694b87956febaf98726e02106590958b3e"
        ),
        "translations/chapters/05/translation.md": (
            "7a82a190cbe45293288e136e070e275ec5063133b9afc17c1a9ac96afde87e7d"
        ),
        "translations/chapters/06/adzom-audit.json": (
            "886ea37f3ece17227b4b101cbab6a3d04658bef9981ce755c8a25340c05d1380"
        ),
        "translations/chapters/06/note-map.json": (
            "8431ce0f7939d19423e95cf4306b781d81ecf9dbc427b57cbcae714099ca1bb3"
        ),
        "translations/chapters/06/segmentation.json": (
            "319234e717a6789146278d3c4121785362f504e82d1f8146f840d09d37b9d50b"
        ),
        "translations/chapters/06/source.md": (
            "29b3b89c6461cb1a24d1e9d328ec4f3f02eda8295ce9a0c5ea7ccd91ef9a79d9"
        ),
        "translations/chapters/06/translation.md": (
            "6e2bd12e8d0dbee53bdf17e184cd2cb730b2aa7b1ecb39cc938370855fb11988"
        ),
        "translations/chapters/07/adzom-audit.json": (
            "986493860a84210ced3639f88700e9da4fa71ebf20e9698955103cc391bd68a3"
        ),
        "translations/chapters/07/note-map.json": (
            "2c93b4ab46c7dde2190144cabc841492044ec500080c4bf9901f263fffd15b89"
        ),
        "translations/chapters/07/segmentation.json": (
            "32ef876d29a4bb0d3f1e0438a90112b98427966fb52087da1ea6e9cb533062c6"
        ),
        "translations/chapters/07/source.md": (
            "02eaaf0774ceda5510dfe8f2ffbc67b9bd8e18e4f32c3e2de7ddefb9914f438b"
        ),
        "translations/chapters/07/translation.md": (
            "2f28500d9101ede5c6b476838a58af7f892c45cec965c11b8459fc3ab61666fb"
        ),
        "translations/chapters/08/adzom-audit.json": (
            "e07e0a26fb42f045813bc2bc7ca6a5adc1903ebdc30988ad05a2a06207529c3d"
        ),
        "translations/chapters/08/note-map.json": (
            "bd665a3f7f59e7e8dbf9d0196461a916875f3178c4f355cdef2dc95c2bab50c1"
        ),
        "translations/chapters/08/segmentation.json": (
            "5644b5b062721cf79f0e26e36fe4560728e790b8e3142c06b274b50d9b22ac04"
        ),
        "translations/chapters/08/source.md": (
            "1a81db08209fd0813fe9b1cfc017e89454286f72f10c792b2eda5be9ad059b95"
        ),
        "translations/chapters/08/translation.md": (
            "7f1213b62bd6b79f0d6a6333108866d4462fec56f9a918c8f82e6cf146a8456f"
        ),
        "translations/coverage.json": "6aa402217f95610303af33d55f7cb1c9d66e73881abf5f997ff6af8645f97800",
        "translations/machine.json": "fe02c47cae20f46adf926fa22c691b1fcb3b44a94ac1abde3b01d4520bc9927e",
    },
    "root-v1": {
        "AGENTS.md": "d12a92da3151ac74995a2f81b517a2329730aa09b441de99b3c81723be1edf71",
        "DECISIONS.md": "138e4a35e028a9be6df7127e66cb58263b83c671dad47f6ea12d7aebe6070693",
        "PROJECT-STATUS.md": "acdbb89fca25d3cb83a94aa2680469c48c67ab4c91e79afd3584dc78299cabc6",
        "diplomatic/root-tantra-v1/release/reading.json": (
            "d0f03b58e4e60ae8db730dfe2a498742d4e9d2e3f4d74fa5bdb13c9574c9b309"
        ),
        "paired/MANIFEST.json": "554b8082aa743b7aacad5069b7b4eeafafe6bdb293257cbf19427284065a207b",
        "paired/source.md": "f25ec78468cc5120426ad59e689d8708159a42fa16d5aa3869a990b53f31cc4c",
        "paired/translation.md": "aaab16250bfb25a835a32e3ffb79ba8d946e07b2aa3b1ba251b1c1b62f68ae79",
        "translations/2026-09-26-full-draft/PROPOSED-GLOSSARY.csv": (
            "fe9509a5e6d7f15b036e8587c477d0305952292e66e0fd9ffcbf616ee072bcc8"
        ),
        "translations/2026-09-26-full-draft/PROPOSED-USAGES.csv": (
            "3ce485ad2b9fbe9fc06135a6f1401ec9903f9eca8e475de63fa458516940b9aa"
        ),
        "translations/2026-09-26-full-draft/REVIEW-NOTES.md": (
            "024e783bbca95a5b1cdbb18e599a7af9ffe83ba5225e71c0cd5350d47a89ce04"
        ),
        "translations/2026-09-26-full-draft/SCAN-ONLY.md": (
            "c59cfb3c8e00d8c9f9302346875881f19a4f631885c817e023dbf5f3bcfb658a"
        ),
        "translations/2026-09-26-full-draft/USAGE-README.md": (
            "586e1d7150c5539ade4e3785fea48b496d2bfbb98bc54c8abdf72f7e5970d2d2"
        ),
        "translations/2026-09-26-full-draft/USAGE.csv": (
            "1dc5736ad1405587a6b53dadbab579e268ccd5e0f63f945c847bdaf9945a70ac"
        ),
        "translations/2026-10-01-golden-aligned/COVERAGE.json": (
            "a51d0ee96d465250d89203fad76baff9f7a1617c4a1a9e30308abafed76d291c"
        ),
        "translations/2026-10-01-golden-aligned/LEGACY-NOTES.md": (
            "38299c7529dfeccdf810813015da0c8731af276fe94e0dcefea8d7eeec3b3b64"
        ),
        "translations/2026-10-01-golden-aligned/SOURCE-ANNOTATIONS.json": (
            "36ac2d93f3d73b2c1d494c6f75544eac7b10c6ed8fa61af631e6be673b46567b"
        ),
        "translations/2026-10-01-golden-aligned/edition.json": (
            "9ca19104ca938208969be38ec6456c5bea186b717a462efa3f8ae6791b040c5d"
        ),
        "translations/HANDOFF.md": "4c9eea8b4c91c5511b48d123b35d6d35ffcd31753e98c7876d2b6103a353f14e",
    },
}
POLICY_HASHES = {
    "AGENTS.md": "2532b82a0464e31e50c624b7a6d0c102992c91fd48bb331f983b0140b58ac16e",
    "DECISIONS.md": "872bafbdf79b4b0400686e0d4e18e349f78993d012f7c733bdc1c45258541eb5",
    "FORMAT.md": "c4c6d00ff8cb09dea5743368087da735c7adb86fde0692c3a10594a5ccba7b98",
    "PROJECT-STATUS.md": "10465e76fd305649dec1ee0c28920aa840689256dbafa84d8b86885f956ad8b5",
    "glossary/expanded_tibetan_english_glossary.csv": (
        "f767cd8af409bc16a6ed41bb086d23d1f204cb6db76c48189c168a9a95401da7"
    ),
    "guidelines/tibetan_translation_standard_v2.md": (
        "dba2654f0790ffb3e3c59a71097588a11d18b0122d26a3e46beb82045d0cc32f"
    ),
    "translations/HANDOFF.md": "c41d5466c15f287d0d13498b5f7f0b80a3e7de55c96386399ae36c1d2898d5a7",
}

PINNED_FILES["root-v1"]["diplomatic/release-v1/reading.json"] = (
    "9568750ca9634ca9c5d55e4186b3b88d17550f81d51acd156ffc79dddd798cb6"
)

PINNED_FILES["root-v1"]["diplomatic/chapter-02-v1/DECISIONS.json"] = (
    "d287ca3d94d2ee4ee7384ece14fbcb153bf2272571b7c33144b52d0a270ab55c"
)

PINNED_FILES["root-v1"]["translations/2026-10-01-golden-aligned/REVIEW.md"] = (
    "7b3b4510d4bb1414ffcc5c56dd04146e9fd3fdb0fe1373fb8be02c58519b7b33"
)
