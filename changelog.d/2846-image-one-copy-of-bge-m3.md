### Changed
- **The container image build keeps one copy of the bge-m3 model.** The build downloaded it twice, once as
  `pytorch_model.bin` and once as a `model.safetensors` that the Hugging Face conversion bot publishes
  for it (2.27 GB each). The app never read the second copy. The build now keeps the first one only;
  the model loads from it unchanged.
