"""Request bodies of the API outline (slide 12): login, firmware, campaign, check-in, result.

Owner: Huyen. Part of the Firmware Rollout Platform demo (KITS 2026 OJT2, DASAN, Team 1)."""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from .core import EXAMPLE_CHECKSUM, demo_sign

# ---------------------------------------------------------------- schema
class LoginIn(BaseModel):
    email: str = Field(examples=["dev@demo.vn"])
    password: str = Field(examples=["demo123"])


class FirmwareIn(BaseModel):
    model: str = Field(examples=["MODEL-A"])
    versionNo: str = Field(pattern=r"^\d+\.\d+\.\d+$", examples=["3.2.0"])
    releaseNotes: str = Field(default="", examples=["Fix memory leak in PPPoE client. Bootloader upgraded to 2.1."])
    checksum: str = Field(pattern=r"^[0-9a-fA-F]{64}$", description="SHA-256 (64 hex characters)",
                          examples=[EXAMPLE_CHECKSUM])
    fileUrl: str = Field(examples=["https://cdn.demo/fw/MODEL-A-3.2.0.bin"])
    minRequiredVersion: str = Field(default="0.0.0", pattern=r"^\d+\.\d+\.\d+$", examples=["3.0.0"])
    signingKeyId: str = Field(default="dasan-release-2026", examples=["dasan-release-2026"], description="Signing key of the build system")
    signature: str = Field(pattern=r"^[0-9a-fA-F]{64,}$", description="Digital signature of the image (demo: sha256(keyId|checksum))",
                           examples=[demo_sign("dasan-release-2026", EXAMPLE_CHECKSUM)])
    securityVersion: int = Field(default=0, ge=0, description="Anti-downgrade counter; bumped by releases that fix security vulnerabilities")


class WaveIn(BaseModel):
    percent: int = Field(ge=1, le=100, examples=[10])
    minSuccessPercent: int = Field(default=98, ge=1, le=100)
    soakMinutes: int = Field(default=0, ge=0)


class CampaignIn(BaseModel):
    name: str = Field(examples=["Rollout MODEL-A 3.2.0"])
    campaignType: Literal["UPGRADE", "ROLLBACK"] = Field(default="UPGRADE", description="ROLLBACK = emergency return after a firmware is deprecated")
    firmwareId: str = Field(description="Target firmware (for ROLLBACK: a safe version the devices ran before)")
    rollbackFromFirmwareId: Optional[str] = Field(default=None, description="ROLLBACK only: the faulty firmware the devices are running")
    targetGroupId: str = Field(examples=["g-hanoi"])
    waves: List[WaveIn] = Field(examples=[[{"percent": 1, "minSuccessPercent": 98, "soakMinutes": 60},
                                           {"percent": 10, "minSuccessPercent": 98, "soakMinutes": 60},
                                           {"percent": 50, "minSuccessPercent": 98, "soakMinutes": 30},
                                           {"percent": 100, "minSuccessPercent": 98, "soakMinutes": 0}]])
    failureThresholdPercent: int = Field(default=3, ge=1, le=50)
    maxConcurrentDevices: int = Field(default=500, ge=1)
    maxPerAccessNode: int = Field(default=8, ge=1, description="Max devices updating at once on one OLT/PON (ONUs over OMCI)")
    scheduledAt: Optional[str] = None
    ignoreMaintenanceWindow: bool = Field(default=False, description="ADMIN only, ROLLBACK only, with a reason (customer agreed)")
    reason: Optional[str] = None


class CheckInIn(BaseModel):
    serialNo: str = Field(examples=["SN-A-001"])
    model: str = Field(examples=["MODEL-A"])
    currentVersion: str = Field(pattern=r"^\d+\.\d+\.\d+$", examples=["3.0.0"])
    agentState: Literal["IDLE", "BUSY"] = Field(default="IDLE", description="BUSY = the device is still downloading/installing (not in a stable state)")
    lastTaskId: Optional[str] = None
    rolledBackFrom: Optional[str] = Field(default=None, description="Version the bootloader just rolled back from (if any)", examples=[None])


class HealthIn(BaseModel):
    """Health check the device runs after booting the new image, BEFORE commit (fallback needs no network)."""
    bootOk: bool = Field(description="Boot finished; watchdog sees main processes stable for >= 120 s")
    uplinkUp: bool = Field(description="Uplink works: WAN/PPPoE (router, ONT), uplink + LACP (switch), PON ranging (ONU)")
    mgmtReachable: bool = Field(description="Check-in succeeded FROM the new image: management channel not lost")
    configMigrated: bool = Field(description="Configuration migrated and checked; a copy of the old config is kept for downgrade")
    servicesUp: bool = Field(default=True, description="Customer services back: VoIP registered, Wi-Fi broadcasting, service VLANs")
    opticalRxDbm: Optional[float] = Field(default=None, description="Received optical power (ONT/ONU), valid range -28..-8 dBm")


class ResultIn(BaseModel):
    attempt: int = Field(default=1, ge=1, description="Attempt number; reports from an old attempt are rejected (409 STALE_ATTEMPT)")
    outcome: Literal["PROGRESS", "SUCCESS", "FAILED"]
    stage: Optional[Literal["INSTALLING", "VERIFYING"]] = Field(default=None, description="Required when outcome = PROGRESS")
    errorCode: Optional[str] = Field(default=None, description="Required when FAILED, e.g. NETWORK_LOST, CHECKSUM_MISMATCH, BOOT_LOOP, HEALTH_CHECK_FAILED",
                                     examples=["BOOT_LOOP"])
    reportedVersion: Optional[str] = Field(default=None, description="Required when SUCCESS", examples=["3.2.0"])
    durationMs: Optional[int] = None
    health: Optional[HealthIn] = Field(default=None, description="Health check result (recommended with SUCCESS)")


class SimulateIn(BaseModel):
    campaignId: str
    failurePercent: int = Field(default=0, ge=0, le=100, description="Percentage of devices that fail after reboot (boot loop)")
    fastForwardSoak: bool = Field(default=True, description="Fast-forward the clock through each wave's soak time")
