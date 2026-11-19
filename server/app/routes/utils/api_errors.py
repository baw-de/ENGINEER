from fastapi import HTTPException


def api_error_helper(status_code: int, error_type: str, message: str, errors: list[str] | None = None) -> HTTPException:
    # Format error response to match Pydantic's detail structure."""
    detail = [{"type": error_type, "loc": ["body"], "msg": message}]
    if errors:
        detail.extend({"type": "engineer_input_error", "loc": ["body"], "msg": msg} for msg in errors)
    return HTTPException(status_code=status_code, detail=detail)
