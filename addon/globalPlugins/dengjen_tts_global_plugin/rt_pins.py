"""Size and SHA-256 of every fast variant archive the add-on downloads.

To re-pin, set PIPER_RT_REVISION in piper_sources.py to a commit of
https://huggingface.co/datasets/mush42/piper-rt and take each `size` and `lfs.oid`
from /api/datasets/mush42/piper-rt/tree/<commit>.
"""

from typing import NamedTuple


class RTArchivePin(NamedTuple):
    size: int
    sha256: str


RT_ARCHIVE_PINS = {
    "ar_JO-kareem+RT-low.tar.gz": RTArchivePin(
        63549440, "4d80b2d69097fcadd412839bf86b2e7447283b68c92d3778155dc5dd85cbd362"
    ),
    "ar_JO-kareem+RT-medium.tar.gz": RTArchivePin(
        63549440, "29562728488f2ed2b377f86e37bd9032afe76fc592cd7ccb2b42d6be2e641c40"
    ),
    "ca_ES-upc_ona+RT-medium.tar.gz": RTArchivePin(
        63549440, "cd91fe1e9b08b7fd2c4ac0cc538105d545326e6dc030aeb58992af8356635629"
    ),
    "cs_CZ-jirka+RT-low.tar.gz": RTArchivePin(
        63549440, "967e55cce2af7d7a0996e756cb256787ab10a81b98806df01e85e1fda3d40c4a"
    ),
    "cs_CZ-jirka+RT-medium.tar.gz": RTArchivePin(
        63549440, "427ca11777d64e71415338152e0d2df92e8b4e48ed576778669b33641a661ee3"
    ),
    "da_DK-talesyntese+RT-medium.tar.gz": RTArchivePin(
        63549440, "ce488fed27ab4f304bdd350521b70c4d5087c323e16e25042f5cffa65902c3a0"
    ),
    "de_DE-mls+RT-medium.tar.gz": RTArchivePin(
        77568000, "1916869509e1578ec001ba24a5986ab1144a5f857f19590c7c24684f0198808a"
    ),
    "de_DE-thorsten+RT-high.tar.gz": RTArchivePin(
        114237440, "160cb41ac1e2929dc0c3081f8eeb00e3d986efe78ec78dc20f8340af709c171d"
    ),
    "de_DE-thorsten+RT-medium.tar.gz": RTArchivePin(
        63549440, "f9e3e924cd0055fd4543f8b3aecd3d05806f88e240d14dd7783897e74a8e4987"
    ),
    "de_DE-thorsten_emotional+RT-medium.tar.gz": RTArchivePin(
        77096960, "8fec0aa699bc37929623851ce101184bbf73caefad7fdcea408d9249e27eca74"
    ),
    "en_GB-alan+RT-medium.tar.gz": RTArchivePin(
        63549440, "fda7abf99e0aabfba57946e73615f336978cccfcd4527285b3ddb7ac7f2162c4"
    ),
    "en_GB-alba+RT-medium.tar.gz": RTArchivePin(
        63549440, "f41bbe009f721889606d08e75035f12c96a77810ca2730646e7b8cb4d4e9a70a"
    ),
    "en_GB-aru+RT-medium.tar.gz": RTArchivePin(
        77107200, "f1a35a3da5e5b19ab27db31a60f62bd61c53262eaf1a1ade8e9ca491a0587675"
    ),
    "en_GB-cori+RT-high.tar.gz": RTArchivePin(
        114237440, "714c53192b796c27b3a8ecd7034bef722d515722ad0f1e5a6e439ff5bb2f6381"
    ),
    "en_GB-jenny_dioco+RT-medium.tar.gz": RTArchivePin(
        63549440, "58d932b2c6f52c096e1b62682c19dff5f8bfd0b1495d2981ff121a3153171005"
    ),
    "en_GB-northern_english_male+RT-medium.tar.gz": RTArchivePin(
        63549440, "06cb28ae29577822be5043430891b5f7acfb356a7d5c31e22c88766fe1ef6291"
    ),
    "en_US-amy+RT-medium.tar.gz": RTArchivePin(
        63549440, "12bbdab7bceb7af1e4613c2a2775e03ca52ea78add8296da795529a67d3edd95"
    ),
    "en_US-arctic+RT-medium.tar.gz": RTArchivePin(
        77117440, "3d8e758acbde7d7909a8847be8ea1f1941d7aadf5d9d221f4c8782ab368d9021"
    ),
    "en_US-hfc_female+RT-medium.tar.gz": RTArchivePin(
        63549440, "0fe23603deb105ffdff832eb5bfc531d8f038b6d84c76aec521d9b43dd382f05"
    ),
    "en_US-hfc_male+RT-medium.tar.gz": RTArchivePin(
        63549440, "f8613df032d942b36fa9b09ebfd27cbba9e91d6e1081521c17209d49a7c466e9"
    ),
    "en_US-joe+RT-medium.tar.gz": RTArchivePin(
        63549440, "9d673c11076fdc58b398c301d05624fbbe903517007b251a7094f15719845892"
    ),
    "en_US-kristin+RT-medium.tar.gz": RTArchivePin(
        63549440, "21f9d9947854214fce57e08de0d3844e3d6d6b8d3571c8cbdd961d0c4d3c2691"
    ),
    "en_US-kusal+RT-medium.tar.gz": RTArchivePin(
        63549440, "fec66249cd674e290130568cde35532a296b0fc57f6dd91b14d54fe0f8715c19"
    ),
    "en_US-l2arctic+RT-medium.tar.gz": RTArchivePin(
        77137920, "855c9921ee1d189b8964cafea7c75d5dac22f43c4cbd66296d768a47c2db2e57"
    ),
    "en_US-lessac+RT-high.tar.gz": RTArchivePin(
        114237440, "bcab824228d11143324a8a22de902ee273b471cb46ddbd46d888b5264dd2c6ec"
    ),
    "en_US-lessac+RT-low.tar.gz": RTArchivePin(
        63549440, "a5e076b570944a418fd5700ab2c26971fb47d44fc21ba71dbb2f3bfbfbac7032"
    ),
    "en_US-lessac+RT-medium.tar.gz": RTArchivePin(
        63549440, "202e692ecebd3cf4e07d5037ed35914fa143c58feff75a98ed9d9708f743db28"
    ),
    "en_US-libritts_r+RT-medium.tar.gz": RTArchivePin(
        78950400, "7ced4ca44bc776f57bd5ae5a53b553992cdd74eee54a8e5dbd2995212ddd50a3"
    ),
    "en_US-ljspeech+RT-high.tar.gz": RTArchivePin(
        114237440, "3cd3aac6467cf6fba8905504cbebc03af6cd246ea97bc6f581e5a547d7ce6329"
    ),
    "en_US-ljspeech+RT-medium.tar.gz": RTArchivePin(
        63549440, "c3703a118243a595daa6ba4248e6f26ff1fd822dcf8268679122a6fac4d33b95"
    ),
    "en_US-ryan+RT-medium.tar.gz": RTArchivePin(
        63549440, "5b48e36a525991f59f213ccdbc5ebe9bfb151491f1af10c459ec35cc3529e14b"
    ),
    "es_ES-davefx+RT-medium.tar.gz": RTArchivePin(
        63549440, "bbc2eee2e7df9b4d8e54db540269b597ca26773bf50a1e59a440659b9a4e0f03"
    ),
    "es_ES-sharvard+RT-medium.tar.gz": RTArchivePin(
        77086720, "75d00ce05645c743981e714ce5af8c8364d2325dd29c7d8dc94996d99c8b8cb9"
    ),
    "es_MX-ald+RT-medium.tar.gz": RTArchivePin(
        63549440, "58dcbecd958b1e03548c1876c6bed05e6041815d77bb93bc96f97bfa30b973e7"
    ),
    "fi_FI-harri+RT-medium.tar.gz": RTArchivePin(
        63549440, "4f9c681241f339489a632ea3b952e8393f2eb391e210a6e28738ec29507efb05"
    ),
    "fr_FR-mls+RT-medium.tar.gz": RTArchivePin(
        77342720, "b0ffcba8011f814a9dd4f6da1ffd698f677eb733e5a418c5a66e90b0f011d1bd"
    ),
    "fr_FR-siwis+RT-medium.tar.gz": RTArchivePin(
        63549440, "1408b1b85250b1eec18779867893473cb66e1b32370d57198989054288dfe8b9"
    ),
    "fr_FR-upmc+RT-medium.tar.gz": RTArchivePin(
        77086720, "34ef486bd34d2bdc6e72b59bcc5865f49f89ba2df5478313540241d690e67d6c"
    ),
    "hu_HU-anna+RT-medium.tar.gz": RTArchivePin(
        63549440, "d357c75fee9fa1f0173e5a485775eadc273f5314b039d840017b496fe4d0e6ff"
    ),
    "hu_HU-berta+RT-medium.tar.gz": RTArchivePin(
        63549440, "f0b7c8eb120e5df6cd6dd8c6477a55d4abda1c3091746933f45549e33efee65e"
    ),
    "ka_GE-natia+RT-medium.tar.gz": RTArchivePin(
        63559680, "d306fbe231b699cf538e0bfae709dd76c112d7e2c2eb73c0349affa0de13b691"
    ),
    "lb_LU-marylux+RT-medium.tar.gz": RTArchivePin(
        63549440, "89516d35dd83cae5c0b05bee7526b7c78cda8016d253830efce53ffde79ec19f"
    ),
    "ne_NP-google+RT-medium.tar.gz": RTArchivePin(
        77117440, "5b0ab902a05af9be3041760b3107af671e7c9cda4d6be6aafd8ad4585c89aae7"
    ),
    "nl_BE-nathalie+RT-medium.tar.gz": RTArchivePin(
        63549440, "c778b1b9e7b74bce9bacf4e1001e31f071deba29f3a279b7cdc24fecbd948dde"
    ),
    "nl_NL-mls+RT-medium.tar.gz": RTArchivePin(
        77189120, "e484d770d38d1994b904b0b9a00b20a0b9ff3a2c36622ab66d8b32973e8aa5ad"
    ),
    "no_NO-talesyntese+RT-medium.tar.gz": RTArchivePin(
        63549440, "0077a4e31c36b7914ee6f105613773917073ca8c2d284a2e3e61149e89d1a458"
    ),
    "pl_PL-darkman+RT-medium.tar.gz": RTArchivePin(
        63549440, "8efa299e1bccc67cb634b59840ba793dd2138b163bccbd67c73f155796b50132"
    ),
    "pl_PL-gosia+RT-medium.tar.gz": RTArchivePin(
        63549440, "fe79142ed9886f657f715307dc0802f79f894da015315fe407efbab1ac7be000"
    ),
    "pl_PL-mc_speech+RT-medium.tar.gz": RTArchivePin(
        63549440, "3eeca57455c990a2ad47a80fca55aeac41a9cc88e3cb11034da72ecca9566cf3"
    ),
    "pt_BR-faber+RT-medium.tar.gz": RTArchivePin(
        63549440, "cf6f6afd8a0ce7a5b3468cb5e6ba0c68d34fb1876cbe947e339d3b0af11721e3"
    ),
    "pt_PT-tugão+RT-medium.tar.gz": RTArchivePin(
        63549440, "a2a70e0d013b59d7c93aa177ec0255998fc8551421144415c1a15905204ee3a9"
    ),
    "ro_RO-mihai+RT-medium.tar.gz": RTArchivePin(
        63549440, "02824f1094df9b362458fddc28c21958d8569e0e99e68866138f3b313efbeb19"
    ),
    "ru_RU-denis+RT-medium.tar.gz": RTArchivePin(
        63549440, "de607781a743b2c4f03392ed9fff6c1a43b8d2cab6083a527af7c10674bd13e4"
    ),
    "ru_RU-dmitri+RT-medium.tar.gz": RTArchivePin(
        63549440, "e8393fe06618572fb7ccd186bdb1841dee1c4291b9bc8b831943895243da28ce"
    ),
    "ru_RU-irina+RT-medium.tar.gz": RTArchivePin(
        63549440, "8fc9a0d24b4650a73fd6143fc5cfc6fe09daa3fde028419e287636f0761f692a"
    ),
    "ru_RU-ruslan+RT-medium.tar.gz": RTArchivePin(
        63549440, "b3647868fd9d36deaba1fccc2efdf8cac65643defb45159a67ab70d65b9061df"
    ),
    "sk_SK-lili+RT-medium.tar.gz": RTArchivePin(
        63549440, "cb58c3a6f531a032a0d4bc202ad566d03edaeb50c7ce48ab91380759191eab68"
    ),
    "sw_CD-lanfrica+RT-medium.tar.gz": RTArchivePin(
        63559680, "d7ad7dd2c98db21036df61c770e2ee7870e89414574e415bf93152daef8eea8e"
    ),
    "tr_TR-dfki+RT-medium.tar.gz": RTArchivePin(
        63549440, "9270de1edeaa9f6b62649736d42075be04746a533b1c8d6fd8037afc6c0b5f03"
    ),
    "tr_TR-fahrettin+RT-medium.tar.gz": RTArchivePin(
        63549440, "9c24001faff6fd45c95affb87cb1b4504bc11d6d0951a46c3ecb67ecd45da557"
    ),
    "uk_UA-ukrainian_tts+RT-medium.tar.gz": RTArchivePin(
        77086720, "a455e069ac6b4fddfe106dc7d892ad8e0c5add2012a3258fe3b0562ce04674b0"
    ),
    "vi_VN-vais1000+RT-medium.tar.gz": RTArchivePin(
        63549440, "dcc98f65ba648ce064de7d52aeeba42405fa8929ed7a6c349f7749ce05a6991d"
    ),
    "zh_CN-huayan+RT-medium.tar.gz": RTArchivePin(
        63549440, "7f108e77e795ae437a4418f1fad2298af640981df59c201cccb28eb6a51e3630"
    ),
}
