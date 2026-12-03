# -*- coding: utf-8 -*-
"""response.py —— 统一响应包装、错误码与 HTTP 状态码映射。

响应体：成功 {"code":0,"message":"ok","data":{...}}
                 失败 {"code":2004,"message":"文档解析失败","data":null}

状态码口径（方案 A，2026-09-14）：**业务错误按语义映射到对应 HTTP 状态码**
  - 1xxx 认证/权限/参数 → 400 / 401 / 403
  - 2xxx 文件类         → 400 / 409 / 413 / 404 / 500
  - 3xxx 会话与模型类   → 404 / 429 / 502 / 503
  - 5000 内部错误       → 500
这样 curl / APM / 网关 / 压测工具按 HTTP 状态码判定成败时不再把 403 计为成功。
"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException


def ok(data=None, message: str = "ok"):
    return {"code": 0, "message": message, "data": data}


def fail(code: int, message: str, data=None):
    return {"code": code, "message": message, "data": data}


ERROR_MESSAGES = {
    1000: "参数错误", 1001: "未认证或 Token 无效", 1002: "权限不足",
    1004: "接口不存在", 1005: "请求方法不允许", 1006: "资源不存在",
    2001: "文件格式不支持", 2002: "文件超过大小限制", 2003: "文档不存在",
    2004: "文档解析失败", 2005: "重复文档（已跳过）",
    3001: "会话不存在", 3002: "知识库未就绪", 3003: "大模型调用失败/超时",
    3004: "大模型限流", 3005: "大模型鉴权/Key 无效", 3006: "大模型资源不存在",
    4001: "敏感词命中", 5000: "服务器内部错误",
}

# 业务码 → HTTP 状态码（未登记的码按段兜底，见 status_for）
_CODE_STATUS = {
    1000: 400,   # 参数错误
    1001: 401,   # 未认证 → 请重新登录
    1002: 403,   # 权限不足
    1004: 404,   # 接口不存在
    1005: 405,   # 方法不允许
    1006: 404,   # 资源不存在
    2001: 400,   # 文件格式不支持
    2002: 413,   # 文件超过大小限制
    2003: 404,   # 文档不存在
    2004: 500,   # 文档解析失败
    2005: 409,   # 重复文档
    3001: 404,   # 会话不存在
    3002: 503,   # 知识库未就绪
    3003: 502,   # 大模型调用失败/超时（上游故障）
    3004: 429,   # 大模型限流
    3005: 502,   # 大模型鉴权/Key 无效（上游故障）
    3006: 502,   # 大模型资源不存在（上游故障）
    4001: 400,   # 敏感词命中
    5000: 500,   # 服务器内部错误
}

# 兜底：按码段给状态码
_SEG_FALLBACK = {1: 400, 2: 400, 3: 502, 5: 500}


def status_for(code: int) -> int:
    """业务码 → HTTP 状态码。未登记的码按千位段兜底。"""
    if code in _CODE_STATUS:
        return _CODE_STATUS[code]
    return _SEG_FALLBACK.get(code // 1000, 500)


class AppError(Exception):
    """业务异常，携带错误码（见开发技术文档 §4.6）。

    HTTP 状态码默认由 `status_for(code)` 推导，调用方一般只传 (code, message)；
    确有需要时可显式传入第 3 个参数覆盖。
    """

    def __init__(self, code: int, message: str = "", status: int | None = None):
        self.code, self.message = code, message or ERROR_MESSAGES.get(code, "请求失败")
        self.status = status if status is not None else status_for(code)
        super().__init__(self.message)


def _safe_validation_errors(exc: RequestValidationError) -> list:
    """参数校验错误摘要：剔除敏感字段的回显值（口令/密钥），其余输入截断。

    此前直接把 `str(exc.errors())` 返回给调用方，会把提交的口令原文回显在响应里。
    """
    sensitive = {"password", "new_password", "old_password", "api_key", "secret_key", "token"}
    out = []
    for err in exc.errors():
        loc = [str(x) for x in err.get("loc", ())]
        item = {"loc": loc, "msg": err.get("msg", "invalid"), "type": err.get("type", "")}
        field = loc[-1].lower() if loc else ""
        if field in sensitive:
            item["input"] = "<已隐藏>"
        elif "input" in err:
            item["input"] = str(err["input"])[:60]
        out.append(item)
    return out


def register_handlers(app: FastAPI):
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(status_code=exc.status, content=fail(exc.code, exc.message))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422,
                            content=fail(1000, "参数校验失败", _safe_validation_errors(exc)))

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        """路由级 HTTP 错误（404 路由不存在 / 405 方法不允许等）。

        修复点：此前这类响应由 Starlette 默认处理，返回 `{"detail":"Not Found"}`，
        绕过了统一响应体 —— 前端拦截器靠 `'code' in body` 判断，遇到该格式会当作正常数据返回而不抛错。
        """
        code = {404: 1004, 405: 1005}.get(exc.status_code, exc.status_code)
        msg = ERROR_MESSAGES.get(code) or (exc.detail if isinstance(exc.detail, str) else "请求失败")
        return JSONResponse(status_code=exc.status_code, content=fail(code, msg))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        return JSONResponse(status_code=500, content=fail(5000, ERROR_MESSAGES[5000]))
