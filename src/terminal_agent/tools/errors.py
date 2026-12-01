"""Tool error types. Kept in their own module so low-level helpers can raise them."""


class ToolError(Exception):
    """An expected failure, reported to the model as an error result rather than raised."""


class ToolInputError(ToolError):
    """The model's arguments did not match the tool's schema."""
