"""Text embeddings from a small open-source model that runs inside this server.

The model (all-MiniLM-L6-v2, 8-bit ONNX, in data/embedding) needs no API key, no network,
and no paid service. Claude and Groq have no embedding endpoint this app could reuse.
"""
from __future__ import annotations

import os
from pathlib import Path
import threading
import unicodedata
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    import numpy as np

MODEL_DIRECTORY = Path(__file__).resolve().parent.parent / "data" / "embedding"
MODEL_VERSION = "all-MiniLM-L6-v2-int8-1"   # Change this with the model: it triggers a full re-index.
DIMENSIONS = 384
MAX_TOKENS = 256
BATCH_SIZE = 32


class EmbeddingUnavailable(Exception):
    """The model or its runtime could not be loaded on this machine."""


def _is_punctuation(char: str) -> bool:
    code = ord(char)
    return 33 <= code <= 47 or 58 <= code <= 64 or 91 <= code <= 96 or 123 <= code <= 126 or unicodedata.category(char).startswith("P")


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF or 0x20000 <= code <= 0x2CEAF or 0xF900 <= code <= 0xFAFF


class WordPiece:
    """The uncased BERT tokenizer this model was trained with."""

    def __init__(self, vocabulary: Path) -> None:
        # Split on newlines only: the vocabulary itself contains other line-separator characters.
        words = vocabulary.read_text(encoding="utf-8").rstrip("\n").split("\n")
        self.ids = {word: index for index, word in enumerate(words)}
        self.unknown, self.start, self.end = self.ids["[UNK]"], self.ids["[CLS]"], self.ids["[SEP]"]

    @staticmethod
    def _words(text: str) -> list[str]:
        spaced = []
        for char in unicodedata.normalize("NFD", text.lower()):
            category = unicodedata.category(char)
            if char.isspace():
                spaced.append(" ")
            elif category == "Mn" or category.startswith("C") or char == "\ufffd":
                continue
            elif _is_punctuation(char) or _is_cjk(char):
                spaced.append(f" {char} ")
            else:
                spaced.append(char)
        return "".join(spaced).split()

    def _pieces(self, word: str) -> list[int]:
        if len(word) > 100:
            return [self.unknown]
        pieces, start = [], 0
        while start < len(word):
            for end in range(len(word), start, -1):
                piece = self.ids.get(("##" if start else "") + word[start:end])
                if piece is not None:
                    pieces.append(piece)
                    start = end
                    break
            else:
                return [self.unknown]
        return pieces

    def encode(self, text: str) -> list[int]:
        tokens: list[int] = []
        for word in self._words(text):
            tokens.extend(self._pieces(word))
            if len(tokens) >= MAX_TOKENS - 2:
                break
        return [self.start, *tokens[:MAX_TOKENS - 2], self.end]


class Embedder:
    """Loads the model on first use and keeps it for the life of the process."""

    def __init__(self, directory: Path = MODEL_DIRECTORY) -> None:
        self.directory = directory
        self._lock = threading.Lock()
        self._session = None
        self._tokenizer: WordPiece | None = None

    def _load(self) -> None:
        with self._lock:
            if self._session is not None:
                return
            try:
                import onnxruntime
                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = min(4, os.cpu_count() or 1)
                options.log_severity_level = 3
                self._tokenizer = WordPiece(self.directory / "vocab.txt")
                self._session = onnxruntime.InferenceSession(
                    str(self.directory / "model.onnx"), options, providers=["CPUExecutionProvider"])
            except Exception as error:  # noqa: BLE001 - a missing package, file or CPU feature all mean the same here.
                raise EmbeddingUnavailable("The embedding model could not be loaded.") from error

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """Return one unit-length vector per text, in the same order."""
        self._load()
        import numpy as np
        encoded = [self._tokenizer.encode(text) for text in texts]
        vectors = np.zeros((len(encoded), DIMENSIONS), dtype=np.float32)
        # Similar lengths share a batch, so short texts are not padded to the longest one.
        order = sorted(range(len(encoded)), key=lambda index: len(encoded[index]))
        for start in range(0, len(order), BATCH_SIZE):
            batch = order[start:start + BATCH_SIZE]
            width = max(len(encoded[index]) for index in batch)
            tokens = np.zeros((len(batch), width), dtype=np.int64)
            mask = np.zeros_like(tokens)
            for row, index in enumerate(batch):
                tokens[row, :len(encoded[index])] = encoded[index]
                mask[row, :len(encoded[index])] = 1
            try:
                output = self._session.run(None, {"input_ids": tokens, "attention_mask": mask,
                                                  "token_type_ids": np.zeros_like(tokens)})[0]
            except Exception as error:  # noqa: BLE001
                raise EmbeddingUnavailable("The embedding model could not run.") from error
            weights = mask[:, :, None].astype(np.float32)
            pooled = (output * weights).sum(axis=1) / weights.sum(axis=1)
            vectors[batch] = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9)
        return vectors
