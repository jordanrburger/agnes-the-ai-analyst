### Internal
- The macOS client's transport-independent chat code now lives in a separate
  `AgnesCore` Swift library (AG-UI event decoding, the transcript model and its
  reducer, the markdown parser, interactive cards, the generated vocabulary and
  the colour tokens) that also builds for iOS 17, so a future iPhone app can
  reuse it. The macOS app behaves as before; CI builds `AgnesCore` for the iOS
  Simulator.
