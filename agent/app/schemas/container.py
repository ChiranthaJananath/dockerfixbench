from pydantic import BaseModel


class ContainerCreate(BaseModel):
    name: str
    enabled: bool = True


class ContainerUpdate(BaseModel):
    enabled: bool | None = None


class ContainerResponse(BaseModel):
    id: int
    name: str
    enabled: bool

    class Config:
        from_attributes = True
