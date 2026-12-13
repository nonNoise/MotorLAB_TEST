import argparse
import os
import uvicorn

parser = argparse.ArgumentParser(description="MotorLab: demo and read-only IgH commissioning")
parser.add_argument("--port", type=int, default=8876)
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--allowed-host", action="append", default=[])
args = parser.parse_args()
os.environ["MOTORLAB_ALLOWED_HOSTS"] = ",".join(["127.0.0.1", "localhost", *args.allowed_host])
uvicorn.run("motorlab.server:app", host=args.host, port=args.port, workers=1)
