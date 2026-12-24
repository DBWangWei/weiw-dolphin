"""Reserved for a future, separately authorized calculation sandbox.

There is no execution backend. No model output is evaluated as code.
"""

from errors import ReaderError


def verify_calculation(expression: str):
    raise ReaderError("尚未启用计算沙箱。回答中的计算过程未经本机执行验证。")
