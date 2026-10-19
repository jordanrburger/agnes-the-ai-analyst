### Fixed

- Serving `/marketplace.git/*` and a data app's git remote no longer forks the whole API process for every `git http-backend` call. The child is started with `posix_spawn` through `subprocess.Popen` and its pipes are attached to the event loop, instead of the event loop's own fork, which copied the page tables of a multi-gigabyte process while holding the GIL; measured in a 1.6 GB process, a spawn drops from 31 ms to 0.2 ms and stops stalling every other thread for 20 ms.
