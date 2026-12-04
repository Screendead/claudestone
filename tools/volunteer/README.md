# Claudestone volunteer worker

Thank you for lending your computer. This runs searches for Minecraft redstone designs (piston doors) on your
processor. Each search is a fixed piece of work: the same input gives the same answer on any computer, so we can
check any result by running it again.

You build the search programs yourself from this repository, so you run nothing we compiled. Work comes from the
repository too (`git pull`), and results go back as one text file you choose to send.

What it does and does not do:

- It runs only when you start it, and stops when you close its window or press Ctrl+C.
- The worker itself never uses the network. `git clone`, `git pull` and the Rust build (which may download Rust's
  package index) do, when you run them.
- It uses every core of your processor at normal priority, unless you start it with `--gentle`.
- It keeps the computer awake while it runs (Windows only), and lets it sleep again when it stops.
- Everything it writes goes in `tools\volunteer\work` inside the clone. Delete the clone and it is gone.

## 1. Install the tools (once)

You need Git, Python 3.11 or newer, and Rust. Installing them needs administrator rights.

1. **Git:** https://git-scm.com/downloads. The installer's default answers are fine.
2. **Python:** https://www.python.org/downloads/, the current Python 3. On the installer's first screen tick
   **"Add python.exe to PATH"**, then click **Install Now**.
3. **Rust:** https://rustup.rs, download `rustup-init.exe` and run it. On Windows Rust needs Microsoft's C++ build
   tools: if they are missing, the installer offers to install the **Visual Studio Build Tools** (the "Desktop
   development with C++" workload, a few GB). Accept, let that finish, then press Enter in the Rust installer to take
   its default installation.

Then open a **new** command window (Start menu, type `cmd`, Enter) so it sees all three, and check:

    git --version
    python --version
    cargo --version

On macOS or Linux, use `python3` wherever this page says `python`.

## 2. Get the repository and build (once, and after each update)

Pick a folder to keep it in (for example your Documents folder), then:

    cd %USERPROFILE%\Documents
    git clone https://github.com/Screendead/claudestone
    cd claudestone
    python tools/volunteer/worker.py setup

`setup` builds the two search programs (`compose` and `probe`) from the source in `redsim\` (a few minutes the first
time), then runs the **selftest**: a few searches whose answers we know, every line of output compared with ours
(about a minute and a half). It must end with `Selftest passed`. If it says `SELFTEST FAILED`, please do not run any
work; send us the file `tools\volunteer\work\selftest-report.json` instead.

## 3. Run your share of a batch

We tell you the batch's name and your share. With two computers, the first runs:

    python tools/volunteer/worker.py run sweep-001 --part 1/2

and the second:

    python tools/volunteer/worker.py run sweep-001 --part 2/2

(One computer alone leaves out `--part`.) It prints a line each time a piece of work finishes, with a rough estimate
of the time left.

- **To stop:** press Ctrl+C or close the window. Finished work is kept.
- **To carry on later:** run the same command again. It skips everything already done; at most the pieces that were
  running when you stopped are done again.
- **To keep using the computer comfortably while it runs:** add `--gentle`. The work then runs at lower priority and
  takes longer only while you are busy.
- **To use fewer cores:** add `--processes 16` (or any number). By default it runs one search per hardware thread.
- **To see the batches there are:** `python tools/volunteer/worker.py list`.

If a piece of work fails, the worker says so, keeps going with the rest, and records the failure in the results;
you do not need to do anything about it.

## 4. Updates

When we say there is a new batch or a fix:

    git pull
    python tools/volunteer/worker.py setup

If you forget, the worker tells you: it will not run a batch that needs a newer build, nor run after a `git pull`
that changed the search programs until `setup` has rebuilt them. Your finished results stay where they are.

## 5. Send the results back

When it says `All done` (or whenever you want to send what is finished so far):

    python tools/volunteer/worker.py paste sweep-001

This writes one text file, `tools\volunteer\work\results-sweep-001-<random name>.txt`. This is how we would like
results back:

1. Sign in at https://gist.github.com (a free GitHub account).
2. Drag the file onto the page, choose **Create secret gist** on the green button's menu, and click it.
3. Send us the address of the page it opens.

A secret gist is not listed or searchable; only people with its address can see it. Please do not post results
in an issue or a pull request on the repository: those are public. If you would rather not use GitHub at all, run
`python tools/volunteer/worker.py pack sweep-001` instead, which writes the same results as one zip in
`tools\volunteer\work`, and send us that file any way you like.

Either file holds only the search results with how long each piece took, a random name for this clone (so we can
tell your two computers' results apart), which revision of the code you built and with which Rust version, and the
selftest report (which also names your operating system and Python version). Nothing about you, and no other details
of your computer.

## Two computers

Clone and run `setup` on each computer separately, and give each its own `--part`. Running the same part on both
only does the same work twice.
