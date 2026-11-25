### Changed
- **The container image is about 2.3 GB smaller.** The build downloaded the bge-m3 model twice, once as
  `pytorch_model.bin` and once as a `model.safetensors` that the Hugging Face conversion bot publishes
  for it. The build now keeps the first copy only; the model loads from it unchanged.
