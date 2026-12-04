# Claudestone volunteer kit

Thank you for lending your computer. This kit runs searches for Minecraft redstone designs (piston doors) on
your processor. Each search is a fixed piece of work: the same input gives the same answer on any computer, so
we can check any result by running it again.

What it does and does not do:

- It runs only when you start it, and stops when you close its window or press Ctrl+C.
- It never uses the internet. Work comes to you as a zip of files; results go back as one zip you send us.
- It needs no administrator rights and installs nothing except Python, which you install yourself.
- It uses every core of your processor at normal priority, unless you start it with `--gentle`.
- It keeps the computer awake while it runs (Windows only), and lets it sleep again when it stops.

## 1. Install Python (once)

1. Go to https://www.python.org/downloads/ and download the current Python 3 for Windows (3.11 or newer).
2. Run the installer. On its first screen tick **"Add python.exe to PATH"**, then click **Install Now**.
3. To check: open the Start menu, type `cmd`, press Enter, and in the black window type `python --version`.
   It should print `Python 3.11` or higher.

## 2. Unzip the kit

Right-click the kit zip, choose **Extract All...**, and extract it somewhere you will find again, for example
`Documents`. You get a folder `claudestone-volunteer` containing `worker.py`, this README, `bin`, and
`selftest`.

Windows may warn that the programs in `bin` are from an unknown publisher (they are not signed). If Windows
Defender SmartScreen or your antivirus stops them, allow them, or tell us and do not continue.

## 3. Open a command window in that folder

Open the `claudestone-volunteer` folder in File Explorer, click the address bar at the top, type `cmd` and
press Enter. A black command window opens, already in the right folder.

## 4. Run the selftest

    python worker.py selftest

It runs a few searches whose answers we already know (about two minutes) and compares every line of output
with ours. It must end with `Selftest passed`. If it says `SELFTEST FAILED`, please do not run any work: send
us the file `selftest-report.json` from the kit folder instead.

## 5. Run a batch of work

We send you a batch as a zip, for example `sweep-001.zip`. Extract it **into the kit folder**, so that you have
`claudestone-volunteer\sweep-001\batch.json`. Then:

    python worker.py run sweep-001

It prints a line each time a piece of work finishes, with a rough estimate of the time left.

- **To stop:** press Ctrl+C or close the window. Finished work is kept.
- **To carry on later:** run the same command again. It skips everything already done; at most the pieces
  that were running when you stopped are done again.
- **To keep using the computer comfortably while it runs:** add `--gentle`
  (`python worker.py run sweep-001 --gentle`). The work then runs at lower priority and takes longer only
  while you are busy.
- **To use fewer cores:** add `--processes 16` (or any number). By default it runs one search per hardware
  thread.

If a piece of work fails, the worker says so, keeps going with the rest, and records the failure in the
results; you do not need to do anything about it.

## 6. Send the results back

When it says `All done` (or whenever you want to send what is finished so far):

    python worker.py pack sweep-001

This writes one file, `results-sweep-001.zip`, next to the batch folder. Send us that file the same way you
received the batch. It contains only the search results with how long each piece took, a random name for this copy of the kit
(so we can tell your two computers' results apart), and the selftest report (which also names your operating
system and Python version). Nothing about you, and no other details of your computer.

## Two computers

Unzip the kit on each computer separately and run the selftest on each. We send each computer its own batch;
running one batch on both computers only does the same work twice.
