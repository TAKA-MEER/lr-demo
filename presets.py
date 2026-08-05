"""
presets.py

Domain-specific support for power electronics / transformer testing:

  - EE_VOCABULARY: common Japanese electrical-engineering and transformer
    test terms, always added to Whisper's vocabulary hint (in addition to
    whatever columns/aliases the user has configured) so jargon is
    recognized correctly even before it's typed in as a column name.
"""

EE_VOCABULARY = [
    # Units
    "ボルト", "キロボルト", "アンペア", "ミリアンペア", "オーム", "キロオーム",
    "メガオーム", "ワット", "キロワット", "ヘルツ", "ボルトアンペア",
    "キロボルトアンペア", "パーセント", "度",
    # Transformer test items
    "巻線抵抗", "絶縁抵抗", "耐電圧試験", "耐圧試験", "変圧比", "極性",
    "極性確認", "損失", "無負荷損", "負荷損", "励磁電流", "温度上昇",
    "絶縁油", "油温", "騒音", "振動", "接地抵抗", "短絡試験", "開放試験",
    "誘導耐電圧", "商用周波耐電圧", "インパルス試験", "部分放電",
    # Structure / phases
    "一次側", "二次側", "三次側", "一次巻線", "二次巻線", "U相", "V相", "W相",
    "中性点", "タップ", "タップ切替", "銘板", "定格",
    # Common judgement / status words
    "合格", "不合格", "良好", "異常", "正常", "判定",
    # Common instrument/ID words
    "製造番号", "器物番号", "試験番号", "検査員", "測定者",
]
