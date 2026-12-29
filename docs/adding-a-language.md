# Adding a printer language

An encoder turns pages of pixels into the bytes one family of printers understands. Most are 30 to 100 lines.

1. Find the maker's programming manual. The commands that matter are the ones for raster graphics: how to start a
   page, set the resolution, send a row or a band of dots, and end the page.
2. Write a class in `src/printglot/langs/`, next to its closest relative:

```python
from ..halftone import ink_bits
from .base import Language, each_copy


class Example(Language):
    id = "example"
    title = "Example raster"
    group = "Label"
    examples = "Example LP-100 and LP-200"
    dpis = (203,)
    default_dpi = 203
    default_media = "na_index-4x6_4x6in"
    media_names = ("na_index-4x6_4x6in",)

    def encode(self, pages, job, printer):
        for page in each_copy(pages, job.copies):
            bits = ink_bits(page.image)              # rows of packed bits, 1 = ink
            rows, bytes_per_row = bits.shape
            yield b"START %d,%d\r\n" % (bytes_per_row, rows)
            yield bits.tobytes()
            yield b"PRINT\r\n"
```

3. Add the class to the list in `src/printglot/langs/__init__.py`.
4. Test it in `tests/test_languages.py`. Use someone else's interpreter if there is one. If not, write a decoder from
   the manual in `tests/decoders.py` and compare every dot. Make it refuse whatever the manual forbids, such as fields
   that are too long. Call `evidence(...)` last, so it is recorded only on success.
5. If somebody else has a driver for this language, print a page with it and add a case to
   `tests/test_second_driver.py`. Your decoder has to read that driver's output too. This step found real mistakes in
   four languages that had passed step 4.
6. If printers of this kind can be recognized, add their command names to `COMMAND_MAP` in `src/printglot/deviceid.py`,
   and their brands and models to `src/printglot/guide.py`. Then run `python scripts/make_brands.py`.

## Printers that answer back

Some printers take the next message only after they have answered the last one. Yield a `Step` for such a message:

```python
from ..talk import Step

yield Step(b"\x55\x55...", wait=lambda said: b"\x55\x55\xe4" in said, timeout=10, need=True)
```

`wait` sees everything the printer has said since the message went out. It may raise a `PrintglotError` when the printer reports a
problem, such as no paper. Connections that can listen (`ble://`, `bluetooth://`, `serial://`, `socket://`) do so. For every other
connection a `Step` is just its bytes, so files and `convert` work as before. A new Bluetooth Low Energy printer also needs a line in
the table at the top of `src/printglot/transports/ble.py`. Test it against a small stand-in, as `tests/more_decoders.py` does.

## Rules that keep this honest

- Never copy code from a GPL driver. Read the manual, or run the driver as a separate program with the `ppd` language. If
  there is no manual and you learn the format by reading such a driver, write down the format in your own words, write the
  encoder from those notes, and say so in [NOTICE](../NOTICE).
- Text from a document or a printer must not become a command. Pass names through `ascii_name()`.
- Yield bytes as you go. Slow ports and large pages depend on it.
