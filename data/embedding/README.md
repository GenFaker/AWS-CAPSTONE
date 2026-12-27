# Embedding model

`model.onnx` is [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
(Apache License 2.0), exported to ONNX and quantized to 8-bit integers so it is small enough to ship with the
app. `vocab.txt` is its unmodified vocabulary. It turns text into 384-number vectors on the server's own CPU;
nothing is sent anywhere.

It was made from the ONNX export published at
`https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz`
(SHA-256 `913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3`) with:

```python
from onnxruntime.quantization import QuantType, quantize_dynamic
quantize_dynamic("onnx/model.onnx", "model.onnx", weight_type=QuantType.QInt8, reduce_range=True, per_channel=True)
```

If you replace the model, change `MODEL_VERSION` in `services/embeddings.py`. Every dataset is then indexed again.
