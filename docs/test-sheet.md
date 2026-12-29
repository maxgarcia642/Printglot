# Test sheet

Fill in one copy for each physical printer. A printer is listed as tested only after this.

| | |
|---|---|
| Printer (maker and model) | |
| Language and connection (`printglot list`) | |
| Computer and system it was printed from | |
| Printglot version (`printglot --version`) | |
| Date and name | |

Print the test page with `printglot test` and the printer's name, put it next to the same page as a PDF, and check:

| Check | Yes / no | Notes |
|---|---|---|
| The frame is the same distance from all four edges | | |
| The lines of 6, 8, 10, 12 and 18 point text are readable | | |
| All 16 gray steps can be told apart (not expected on receipt, label and dot-matrix printers) | | |
| The seven color blocks are red, green, blue, cyan, magenta, yellow and black | | |
| The 0.25 point line has no gaps | | |

Then print from ordinary programs:

| Check | Yes / no | Notes |
|---|---|---|
| A PDF from a PDF reader | | |
| A photo | | |
| A web page | | |
| Two copies, on both sides, with the back the right way up | | |
| Canceling halfway leaves the printer ready for the next job | | |
| With no paper loaded, the job waits or says so, and prints once paper is back | | |
| Labels and receipts: the cut or gap is in the right place | | |

If anything is wrong, run `printglot doctor` with the printer's name and keep its answer with a photo of the page.
