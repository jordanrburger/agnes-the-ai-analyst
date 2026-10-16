### Internal
- The nightly full-suite run keeps a JUnit report per shard for 30 days and opens, updates or closes one `[nightly] main full suite red` issue assigned to the CI owner. The docker end-to-end job no longer fails when the image build outlasts a fixed 60-second limit, and the rich-extras job no longer fails on environment variables that torch and Qt set at import.
