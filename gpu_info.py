import subprocess, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DNNL_DEFAULT_DLL"] = "OFF"
os.environ["FLAGS_use_mkldnn"] = "0"
os.environ["FLAGS_allocator_strategy"] = "naive_best_fit"

import paddle
print(f"Paddle version: {paddle.__version__}")
print(f"CUDA available: {paddle.device.cuda.device_count()}")
if paddle.device.cuda.device_count() > 0:
    print(f"GPU: {paddle.device.cuda.get_device_name(0)}")
    print(f"Compute Capability: {paddle.device.cuda.get_device_capability(0)}")
    print(f"CuDNN version: {paddle.__cudnn_version__ if hasattr(paddle, '__cudnn_version__') else 'N/A'}")
