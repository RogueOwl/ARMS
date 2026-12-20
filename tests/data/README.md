Files for `tests/test_smoke.py`.

- `xfa-form.xml`: an XFA form template using what `arms/xfa.py` draws, written by hand.
- `xfa-*.pdf`: a one-line XFA form encrypted by qpdf (through pikepdf), so that
  `arms/pdf_read.py`'s decryption is checked against another implementation:
  RC4 128-bit, AES-128 and AES-256 with no user password, and AES-256 with
  the user password `pw`.
