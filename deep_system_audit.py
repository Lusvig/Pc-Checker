#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DeepSystemAudit - Omfattende Windows Systemanalyse
===================================================

Et 100% READ-ONLY verktøy for Windows systemdiagnostikk.
Scriptet endrer INGENTING på systemet - kun analyse og forslag.

Forfatter: Senior Windows Systems Architect
Versjon: 1.0.0
"""

import os
import sys
import json
import socket
import platform
import re
import argparse
import threading
import subprocess
import ctypes
from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict, namedtuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Tuple, Any, Optional, Union
from dataclasses import dataclass, field
from enum import Enum

# Prøv å importere winreg (kun tilgjengelig på Windows)
try:
    import winreg
    WINREG_AVAILABLE = True
except ImportError:
    WINREG_AVAILABLE = False

# ═══════════════════════════════════════════════════════════════════════════════
#                              KONSTANTER OG ENUMS
# ═══════════════════════════════════════════════════════════════════════════════

class Priority(Enum):
    """Prioritetsnivåer for anbefalinger"""
    CRITICAL = "KRITISK"
    HIGH = "HØY"
    MEDIUM = "MEDIUM"
    LOW = "LAV"


class Status(Enum):
    """Statusnivåer for funn"""
    OK = "ok"
    WARNING = "warning"
    CRITICAL = "critical"
    INFO = "info"
    UNKNOWN = "unknown"


@dataclass
class Finding:
    """Representerer et funn fra analysen"""
    category: str
    title: str
    status: Status
    message: str
    suggestion: str = ""
    expected_benefit: str = ""
    priority: Priority = Priority.LOW
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class CategoryScore:
    """Score for en kategori"""
    name: str
    score: int  # 0-100
    max_score: int = 100
    findings: List[Finding] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════════
#                              FARGEUTSKRIFT
# ═══════════════════════════════════════════════════════════════════════════════

class ColorOutput:
    """Håndterer fargekodet terminal-output med ANSI escape codes"""
    
    # ANSI fargekoder
    RESET = '\033[0m'
    BOLD = '\033[1m'
    DIM = '\033[2m'
    UNDERLINE = '\033[4m'
    
    # Forgrunnsfarger
    BLACK = '\033[30m'
    RED = '\033[31m'
    GREEN = '\033[32m'
    YELLOW = '\033[33m'
    BLUE = '\033[34m'
    MAGENTA = '\033[35m'
    CYAN = '\033[36m'
    WHITE = '\033[37m'
    
    # Lyse varianter
    BRIGHT_RED = '\033[91m'
    BRIGHT_GREEN = '\033[92m'
    BRIGHT_YELLOW = '\033[93m'
    BRIGHT_BLUE = '\033[94m'
    BRIGHT_MAGENTA = '\033[95m'
    BRIGHT_CYAN = '\033[96m'
    BRIGHT_WHITE = '\033[97m'
    
    # Bakgrunnsfarger
    BG_RED = '\033[41m'
    BG_GREEN = '\033[42m'
    BG_YELLOW = '\033[43m'
    BG_BLUE = '\033[44m'
    
    def __init__(self, enabled: bool = True):
        self.enabled = enabled and self._supports_color()
    
    def _supports_color(self) -> bool:
        """Sjekker om terminalen støtter farger"""
        if os.name == 'nt':
            # Aktiver ANSI på Windows 10+
            try:
                kernel32 = ctypes.windll.kernel32
                kernel32.SetConsoleMode(
                    kernel32.GetStdHandle(-11), 7
                )
                return True
            except Exception:
                return False
        return hasattr(sys.stdout, 'isatty') and sys.stdout.isatty()
    
    def _wrap(self, text: str, *codes: str) -> str:
        """Wrapper tekst med fargekoder"""
        if not self.enabled:
            return text
        code_str = ''.join(codes)
        return f"{code_str}{text}{self.RESET}"
    
    def ok(self, text: str) -> str:
        """Grønn tekst for OK-status"""
        return self._wrap(f"✓ {text}", self.BRIGHT_GREEN)
    
    def warning(self, text: str) -> str:
        """Gul tekst for advarsler/tips"""
        return self._wrap(f"💡 {text}", self.BRIGHT_YELLOW)
    
    def critical(self, text: str) -> str:
        """Rød tekst for kritiske funn"""
        return self._wrap(f"⚠️  {text}", self.BRIGHT_RED, self.BOLD)
    
    def info(self, text: str) -> str:
        """Cyan tekst for informasjon"""
        return self._wrap(f"ℹ️  {text}", self.BRIGHT_CYAN)
    
    def header(self, text: str) -> str:
        """Fet overskrift"""
        return self._wrap(text, self.BOLD, self.BRIGHT_WHITE)
    
    def subheader(self, text: str) -> str:
        """Underoverskrift"""
        return self._wrap(text, self.BOLD, self.CYAN)
    
    def dim(self, text: str) -> str:
        """Dempet tekst"""
        return self._wrap(text, self.DIM)
    
    def progress_bar(self, percentage: int, width: int = 30) -> str:
        """Lager en visuell fremdriftslinje"""
        filled = int(width * percentage / 100)
        empty = width - filled
        bar = '█' * filled + '░' * empty
        
        if percentage >= 80:
            color = self.BRIGHT_GREEN
        elif percentage >= 50:
            color = self.BRIGHT_YELLOW
        else:
            color = self.BRIGHT_RED
        
        if self.enabled:
            return f"{color}{bar}{self.RESET} {percentage}%"
        return f"{bar} {percentage}%"
    
    def score_color(self, score: int) -> str:
        """Returnerer farget score basert på verdi"""
        if score >= 80:
            return self._wrap(str(score), self.BRIGHT_GREEN, self.BOLD)
        elif score >= 60:
            return self._wrap(str(score), self.BRIGHT_YELLOW, self.BOLD)
        else:
            return self._wrap(str(score), self.BRIGHT_RED, self.BOLD)


# ═══════════════════════════════════════════════════════════════════════════════
#                              SCORE-KALKULATOR
# ═══════════════════════════════════════════════════════════════════════════════

class ScoreCalculator:
    """Beregner helse-scores basert på funn"""
    
    # Vekting for ulike kategorier (totalt 100)
    CATEGORY_WEIGHTS = {
        'storage': 15,
        'memory': 15,
        'network': 10,
        'boot': 10,
        'bloatware': 5,
        'cpu': 10,
        'integrity': 10,
        'security': 15,
        'gpu': 5,
        'drivers': 5,
    }
    
    @staticmethod
    def calculate_category_score(findings: List[Finding]) -> int:
        """Beregner score for en kategori basert på funn"""
        if not findings:
            return 100
        
        score = 100
        for finding in findings:
            if finding.status == Status.CRITICAL:
                score -= 25
            elif finding.status == Status.WARNING:
                score -= 10
            elif finding.status == Status.INFO:
                score -= 2
        
        return max(0, min(100, score))
    
    @classmethod
    def calculate_total_score(cls, category_scores: Dict[str, int]) -> int:
        """Beregner total systemscore"""
        total = 0
        total_weight = 0
        
        for category, weight in cls.CATEGORY_WEIGHTS.items():
            if category in category_scores:
                total += category_scores[category] * weight
                total_weight += weight
        
        # Legg til ukjente kategorier med lik vekt
        remaining_weight = 100 - total_weight
        unknown_categories = [
            cat for cat in category_scores 
            if cat not in cls.CATEGORY_WEIGHTS
        ]
        
        if unknown_categories and remaining_weight > 0:
            weight_per = remaining_weight / len(unknown_categories)
            for category in unknown_categories:
                total += category_scores[category] * weight_per
                total_weight += weight_per
        
        if total_weight == 0:
            return 100
        
        return int(total / total_weight)


# ═══════════════════════════════════════════════════════════════════════════════
#                              ANBEFALINGSMOTOR
# ═══════════════════════════════════════════════════════════════════════════════

class RecommendationEngine:
    """Genererer brukervenlige forslag basert på funn"""
    
    @staticmethod
    def prioritize_findings(findings: List[Finding]) -> List[Finding]:
        """Sorterer funn etter prioritet"""
        priority_order = {
            Priority.CRITICAL: 0,
            Priority.HIGH: 1,
            Priority.MEDIUM: 2,
            Priority.LOW: 3,
        }
        return sorted(
            findings, 
            key=lambda f: (priority_order.get(f.priority, 4), f.category)
        )
    
    @staticmethod
    def generate_action_list(findings: List[Finding]) -> List[Dict[str, str]]:
        """Genererer en handlingsliste basert på funn"""
        actions = []
        prioritized = RecommendationEngine.prioritize_findings(findings)
        
        for i, finding in enumerate(prioritized, 1):
            if finding.suggestion:
                actions.append({
                    'number': i,
                    'priority': finding.priority.value,
                    'action': finding.suggestion,
                    'benefit': finding.expected_benefit,
                    'category': finding.category,
                })
        
        return actions


# ═══════════════════════════════════════════════════════════════════════════════
#                              HJELPEFUNKSJONER
# ═══════════════════════════════════════════════════════════════════════════════

def run_command(
    cmd: Union[str, List[str]], 
    shell: bool = True, 
    timeout: int = 30
) -> Tuple[bool, str, str]:
    """Kjører en kommando og returnerer (success, stdout, stderr)"""
    try:
        if isinstance(cmd, list):
            result = subprocess.run(
                cmd, capture_output=True, text=True, 
                timeout=timeout, shell=shell,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            )
        else:
            result = subprocess.run(
                cmd, capture_output=True, text=True, 
                timeout=timeout, shell=shell,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            )
        return result.returncode == 0, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return False, "", "Kommando timeout"
    except Exception as e:
        return False, "", str(e)


def run_wmic(query: str) -> Tuple[bool, List[Dict[str, str]]]:
    """Kjører WMIC-spørring og parser output"""
    success, stdout, stderr = run_command(f'wmic {query} /format:csv')
    if not success or not stdout.strip():
        return False, []
    
    lines = [l.strip() for l in stdout.strip().split('\n') if l.strip()]
    if len(lines) < 2:
        return False, []
    
    # Første linje er headers
    headers = [h.strip() for h in lines[0].split(',')]
    results = []
    
    for line in lines[1:]:
        if not line.strip():
            continue
        values = line.split(',')
        if len(values) >= len(headers):
            row = {}
            for i, header in enumerate(headers):
                if header:
                    row[header] = values[i].strip() if i < len(values) else ""
            results.append(row)
    
    return True, results


def run_powershell(script: str, timeout: int = 30) -> Tuple[bool, str, str]:
    """Kjører PowerShell-script"""
    cmd = ['powershell', '-NoProfile', '-NonInteractive', '-Command', script]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        )
        return result.returncode == 0, result.stdout, result.stderr
    except Exception as e:
        return False, "", str(e)


def bytes_to_human(size: int) -> str:
    """Konverterer bytes til lesbar størrelse"""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if abs(size) < 1024.0:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} PB"


def is_admin() -> bool:
    """Sjekker om scriptet kjører med admin-rettigheter"""
    try:
        if os.name == 'nt':
            return ctypes.windll.shell32.IsUserAnAdmin() != 0
        return os.geteuid() == 0
    except Exception:
        return False


def get_registry_value(
    hive: int, 
    key_path: str, 
    value_name: str
) -> Tuple[bool, Any]:
    """Leser en registry-verdi"""
    if not WINREG_AVAILABLE:
        return False, None
    try:
        with winreg.OpenKey(hive, key_path) as key:
            value, _ = winreg.QueryValueEx(key, value_name)
            return True, value
    except (WindowsError, FileNotFoundError, OSError):
        return False, None


def enum_registry_values(hive: int, key_path: str) -> List[Tuple[str, Any]]:
    """Lister alle verdier i en registry-nøkkel"""
    if not WINREG_AVAILABLE:
        return []
    values = []
    try:
        with winreg.OpenKey(hive, key_path) as key:
            i = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, i)
                    values.append((name, value))
                    i += 1
                except WindowsError:
                    break
    except (WindowsError, FileNotFoundError, OSError):
        pass
    return values


# ═══════════════════════════════════════════════════════════════════════════════
#                              ANALYSEMODULER
# ═══════════════════════════════════════════════════════════════════════════════

class BaseAnalyzer:
    """Baseklasse for alle analysemoduler"""
    
    def __init__(self, color: ColorOutput, quick_mode: bool = False):
        self.color = color
        self.quick_mode = quick_mode
        self.findings: List[Finding] = []
        self.admin_required_skipped: List[str] = []
    
    def add_finding(
        self, 
        title: str, 
        status: Status, 
        message: str,
        suggestion: str = "",
        expected_benefit: str = "",
        priority: Priority = Priority.LOW,
        details: Dict[str, Any] = None
    ):
        """Legger til et funn"""
        self.findings.append(Finding(
            category=self.__class__.__name__.replace('Analyzer', '').lower(),
            title=title,
            status=status,
            message=message,
            suggestion=suggestion,
            expected_benefit=expected_benefit,
            priority=priority,
            details=details or {}
        ))
    
    def analyze(self) -> List[Finding]:
        """Kjører analysen - må implementeres av subklasser"""
        raise NotImplementedError
    
    def _check_admin(self, feature: str) -> bool:
        """Sjekker om vi har admin og logger hvis ikke"""
        if not is_admin():
            self.admin_required_skipped.append(feature)
            return False
        return True




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 1: DYPLAGERINGSANALYSE
# ═══════════════════════════════════════════════════════════════════════════════

class StorageAnalyzer(BaseAnalyzer):
    """Analyserer lagring, disker og filsystem"""
    
    def analyze(self) -> List[Finding]:
        """Kjører lagringsanalyse"""
        self._analyze_disk_types()
        self._analyze_smart_health()
        self._analyze_system_folders()
        
        if not self.quick_mode:
            self._analyze_fragmentation()
            self._analyze_partitions()
            self._analyze_restore_points()
        
        return self.findings
    
    def _analyze_disk_types(self):
        """1.1 Identifiserer disktyper (NVMe, SSD, HDD)"""
        success, disks = run_wmic('diskdrive get Model,MediaType,Size,Status')
        
        if not success:
            # Prøv PowerShell som alternativ
            ps_cmd = 'Get-PhysicalDisk | Select-Object FriendlyName,MediaType,Size | ConvertTo-Json'
            success, stdout, _ = run_powershell(ps_cmd)
            if success and stdout.strip():
                try:
                    data = json.loads(stdout)
                    if isinstance(data, dict):
                        data = [data]
                    for disk in data:
                        media_type = disk.get('MediaType', 'Ukjent')
                        name = disk.get('FriendlyName', 'Ukjent disk')
                        size = int(disk.get('Size', 0))
                        
                        if media_type == 'SSD' or 'NVMe' in name.upper():
                            self.add_finding(
                                title="SSD/NVMe disk oppdaget",
                                status=Status.OK,
                                message=f"{name} ({bytes_to_human(size)}) - Rask lagring",
                                details={'disk': name, 'type': media_type, 'size': size}
                            )
                        elif media_type == 'HDD':
                            self.add_finding(
                                title="Mekanisk disk (HDD) oppdaget",
                                status=Status.WARNING,
                                message=f"{name} ({bytes_to_human(size)}) - Tregere enn SSD",
                                suggestion="Vurder oppgradering til SSD for betydelig raskere oppstart og programåpning",
                                expected_benefit="50-80% raskere systemrespons",
                                priority=Priority.MEDIUM
                            )
                except json.JSONDecodeError:
                    pass
            return
        
        for disk in disks:
            model = disk.get('Model', 'Ukjent')
            media_type = disk.get('MediaType', '').lower()
            
            # Gjett disktype basert på navn og mediatype
            is_nvme = 'nvme' in model.lower()
            is_ssd = 'ssd' in model.lower() or 'solid' in media_type
            
            if is_nvme:
                self.add_finding(
                    title="NVMe SSD oppdaget",
                    status=Status.OK,
                    message=f"{model} - Svært rask lagring (opptil 7000 MB/s)",
                    details={'disk': model, 'type': 'NVMe'}
                )
            elif is_ssd:
                self.add_finding(
                    title="SATA SSD oppdaget",
                    status=Status.OK,
                    message=f"{model} - Rask lagring (opptil 550 MB/s)",
                    details={'disk': model, 'type': 'SATA SSD'}
                )
            elif 'fixed' in media_type or 'hdd' in model.lower():
                self.add_finding(
                    title="Mekanisk disk (HDD)",
                    status=Status.WARNING,
                    message=f"{model} - Tradisjonell harddisk (ca. 100-150 MB/s)",
                    suggestion="Vurder oppgradering til SSD for betydelig raskere oppstart",
                    expected_benefit="50-80% raskere systemrespons",
                    priority=Priority.MEDIUM
                )
    
    def _analyze_smart_health(self):
        """1.2 S.M.A.R.T.-helsesjekk"""
        success, stdout, _ = run_command('wmic diskdrive get Status')
        
        if success and stdout:
            if 'OK' in stdout.upper():
                self.add_finding(
                    title="Disk-helse",
                    status=Status.OK,
                    message="Alle disker rapporterer OK status"
                )
            elif 'PRED FAIL' in stdout.upper() or 'FAIL' in stdout.upper():
                self.add_finding(
                    title="Disk-helseadvarsel!",
                    status=Status.CRITICAL,
                    message="En eller flere disker viser tegn på feil",
                    suggestion="BACKUP ALL DATA UMIDDELBART og vurder å erstatte disken",
                    expected_benefit="Forhindrer datatap",
                    priority=Priority.CRITICAL
                )
        else:
            self.add_finding(
                title="Disk-helse",
                status=Status.UNKNOWN,
                message="Kunne ikke sjekke disk-helse"
            )
    
    def _analyze_system_folders(self):
        """1.3 Analyserer systemmapper"""
        windows_path = os.environ.get('SYSTEMROOT', r'C:\Windows')
        
        # WinSxS (Component Store)
        winsxs_path = os.path.join(windows_path, 'WinSxS')
        if os.path.exists(winsxs_path):
            winsxs_size = self._get_folder_size_fast(winsxs_path)
            if winsxs_size > 10 * 1024**3:  # > 10 GB
                self.add_finding(
                    title="WinSxS-mappen er stor",
                    status=Status.WARNING,
                    message=f"Component Store bruker {bytes_to_human(winsxs_size)}",
                    suggestion="Kjør 'Dism /online /Cleanup-Image /StartComponentCleanup' som admin",
                    expected_benefit=f"Kan frigjøre flere GB diskplass",
                    priority=Priority.LOW
                )
        
        # hiberfil.sys (Dvalemodus)
        hiberfil_path = r'C:\hiberfil.sys'
        if os.path.exists(hiberfil_path):
            try:
                # Kan ikke alltid lese størrelsen direkte
                success, stdout, _ = run_command('dir C:\\hiberfil.sys /a')
                if success:
                    # Parse størrelse fra dir output
                    match = re.search(r'([\d,]+)\s+hiberfil\.sys', stdout)
                    if match:
                        size_str = match.group(1).replace(',', '').replace('.', '')
                        hib_size = int(size_str)
                        self.add_finding(
                            title="Dvalefil aktiv",
                            status=Status.INFO,
                            message=f"hiberfil.sys bruker {bytes_to_human(hib_size)}",
                            suggestion="Hvis du ikke bruker dvalemodus: 'powercfg /hibernate off'",
                            expected_benefit=f"Frigjør {bytes_to_human(hib_size)}",
                            priority=Priority.LOW
                        )
            except Exception:
                pass
        
        # Temp-mapper
        user_temp = os.environ.get('TEMP', '')
        system_temp = os.path.join(windows_path, 'Temp')
        
        total_temp_size = 0
        if user_temp and os.path.exists(user_temp):
            total_temp_size += self._get_folder_size_fast(user_temp)
        if os.path.exists(system_temp):
            total_temp_size += self._get_folder_size_fast(system_temp)
        
        if total_temp_size > 1 * 1024**3:  # > 1 GB
            self.add_finding(
                title="Store temp-mapper",
                status=Status.WARNING,
                message=f"Temp-mapper bruker {bytes_to_human(total_temp_size)}",
                suggestion="Kjør Diskopprydding eller slett innhold i %TEMP% manuelt",
                expected_benefit=f"Frigjør opptil {bytes_to_human(total_temp_size)}",
                priority=Priority.LOW
            )
        
        # SoftwareDistribution (Windows Update cache)
        swdist_path = os.path.join(windows_path, 'SoftwareDistribution', 'Download')
        if os.path.exists(swdist_path):
            swdist_size = self._get_folder_size_fast(swdist_path)
            if swdist_size > 500 * 1024**2:  # > 500 MB
                self.add_finding(
                    title="Windows Update cache",
                    status=Status.INFO,
                    message=f"Update-cache bruker {bytes_to_human(swdist_size)}",
                    suggestion="Kjør Diskopprydding og velg 'Windows Update-opprydding'",
                    expected_benefit=f"Frigjør {bytes_to_human(swdist_size)}",
                    priority=Priority.LOW
                )
    
    def _get_folder_size_fast(self, path: str, max_files: int = 1000) -> int:
        """Rask estimering av mappestørrelse"""
        total_size = 0
        file_count = 0
        try:
            for entry in os.scandir(path):
                if file_count >= max_files:
                    break
                try:
                    if entry.is_file(follow_symlinks=False):
                        total_size += entry.stat().st_size
                        file_count += 1
                    elif entry.is_dir(follow_symlinks=False):
                        total_size += self._get_folder_size_fast(
                            entry.path, max_files - file_count
                        )
                except (PermissionError, OSError):
                    continue
        except (PermissionError, OSError):
            pass
        return total_size
    
    def _analyze_fragmentation(self):
        """1.4 Fragmenteringssjekk (kun relevant for HDD)"""
        # Sjekk først om systemdisken er HDD
        success, stdout, _ = run_command('defrag C: /A /U')
        
        if success and stdout:
            # Parse fragmenteringsprosent
            match = re.search(r'(\d+)%\s+(?:fragmented|fragmentert)', stdout, re.IGNORECASE)
            if match:
                frag_percent = int(match.group(1))
                if frag_percent > 10:
                    self.add_finding(
                        title="Disk fragmentering",
                        status=Status.WARNING,
                        message=f"Systemdisken er {frag_percent}% fragmentert",
                        suggestion="Kjør Defragmentering via Optimaliser disker",
                        expected_benefit="Raskere filtilgang på mekanisk disk",
                        priority=Priority.LOW
                    )
                else:
                    self.add_finding(
                        title="Disk fragmentering",
                        status=Status.OK,
                        message=f"Fragmentering er lav ({frag_percent}%)"
                    )
            elif 'SSD' in stdout.upper() or 'solid state' in stdout.lower():
                self.add_finding(
                    title="SSD oppdaget",
                    status=Status.OK,
                    message="SSD trenger ikke defragmentering"
                )
    
    def _analyze_partitions(self):
        """1.5 Partisjonsanalyse"""
        success, volumes = run_wmic(
            'logicaldisk where DriveType=3 get DeviceID,Size,FreeSpace,FileSystem'
        )
        
        if not success:
            return
        
        for vol in volumes:
            drive = vol.get('DeviceID', '')
            try:
                total = int(vol.get('Size', 0))
                free = int(vol.get('FreeSpace', 0))
            except (ValueError, TypeError):
                continue
            
            if total == 0:
                continue
            
            free_percent = (free / total) * 100
            fs = vol.get('FileSystem', 'Ukjent')
            
            if free_percent < 10:
                self.add_finding(
                    title=f"Kritisk lite plass på {drive}",
                    status=Status.CRITICAL,
                    message=f"Kun {bytes_to_human(free)} ({free_percent:.1f}%) ledig av {bytes_to_human(total)}",
                    suggestion="Frigjør plass umiddelbart - slett unødvendige filer eller flytt til ekstern disk",
                    expected_benefit="Forhindrer systemkrasj og ytelsespoblemer",
                    priority=Priority.CRITICAL,
                    details={'drive': drive, 'free': free, 'total': total, 'fs': fs}
                )
            elif free_percent < 15:
                self.add_finding(
                    title=f"Lite plass på {drive}",
                    status=Status.WARNING,
                    message=f"{bytes_to_human(free)} ({free_percent:.1f}%) ledig av {bytes_to_human(total)}",
                    suggestion="Vurder å frigjøre plass - kjør Diskopprydding",
                    expected_benefit="Bedre systemytelse og plass til oppdateringer",
                    priority=Priority.MEDIUM,
                    details={'drive': drive, 'free': free, 'total': total, 'fs': fs}
                )
            else:
                self.add_finding(
                    title=f"Diskplass {drive}",
                    status=Status.OK,
                    message=f"{bytes_to_human(free)} ({free_percent:.1f}%) ledig av {bytes_to_human(total)}",
                    details={'drive': drive, 'free': free, 'total': total, 'fs': fs}
                )
    
    def _analyze_restore_points(self):
        """1.6 Gjenopprettingspunkter"""
        if not self._check_admin("Gjenopprettingspunkter"):
            return
        
        success, stdout, _ = run_command('vssadmin list shadows')
        
        if success and stdout:
            # Tell antall shadow copies
            shadow_count = stdout.lower().count('shadow copy')
            
            if shadow_count > 10:
                self.add_finding(
                    title="Mange gjenopprettingspunkter",
                    status=Status.INFO,
                    message=f"{shadow_count} gjenopprettingspunkter funnet",
                    suggestion="Vurder å redusere antall via Systembeskyttelse-innstillinger",
                    expected_benefit="Frigjør diskplass",
                    priority=Priority.LOW
                )
            elif shadow_count > 0:
                self.add_finding(
                    title="Gjenopprettingspunkter",
                    status=Status.OK,
                    message=f"{shadow_count} gjenopprettingspunkt(er) tilgjengelig"
                )
            else:
                self.add_finding(
                    title="Ingen gjenopprettingspunkter",
                    status=Status.WARNING,
                    message="Ingen gjenopprettingspunkter funnet",
                    suggestion="Aktiver Systembeskyttelse for å kunne rulle tilbake ved problemer",
                    expected_benefit="Mulighet til å gjenopprette systemet ved feil",
                    priority=Priority.MEDIUM
                )




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 2: RAM & MINNEHÅNDTERING
# ═══════════════════════════════════════════════════════════════════════════════

class MemoryAnalyzer(BaseAnalyzer):
    """Analyserer RAM og minnebruk"""
    
    def analyze(self) -> List[Finding]:
        """Kjører minneanalyse"""
        self._analyze_physical_memory()
        self._analyze_pagefile()
        self._analyze_memory_usage()
        self._analyze_top_memory_users()
        
        if not self.quick_mode:
            self._analyze_superfetch()
        
        return self.findings
    
    def _analyze_physical_memory(self):
        """2.1 Fysisk minne-status"""
        success, mem_info = run_wmic(
            'memorychip get Capacity,Speed,MemoryType,DeviceLocator'
        )
        
        total_ram = 0
        ram_speed = 0
        dimm_count = 0
        
        if success:
            for chip in mem_info:
                try:
                    capacity = int(chip.get('Capacity', 0))
                    speed = int(chip.get('Speed', 0))
                    total_ram += capacity
                    if speed > ram_speed:
                        ram_speed = speed
                    if capacity > 0:
                        dimm_count += 1
                except (ValueError, TypeError):
                    continue
        
        # Hent også via OS for tilgjengelig minne
        success2, os_mem = run_wmic(
            'OS get TotalVisibleMemorySize,FreePhysicalMemory'
        )
        
        if success2 and os_mem:
            try:
                total_kb = int(os_mem[0].get('TotalVisibleMemorySize', 0))
                free_kb = int(os_mem[0].get('FreePhysicalMemory', 0))
                used_kb = total_kb - free_kb
                usage_percent = (used_kb / total_kb * 100) if total_kb > 0 else 0
                
                if total_ram == 0:
                    total_ram = total_kb * 1024
                
                # Analyser minnebruk
                if usage_percent > 90:
                    self.add_finding(
                        title="Kritisk høy minnebruk",
                        status=Status.CRITICAL,
                        message=f"{usage_percent:.1f}% av RAM er i bruk ({bytes_to_human(used_kb*1024)} av {bytes_to_human(total_kb*1024)})",
                        suggestion="Lukk ubrukte programmer eller vurder å oppgradere RAM",
                        expected_benefit="Unngår systemtreg og frysing",
                        priority=Priority.HIGH
                    )
                elif usage_percent > 80:
                    self.add_finding(
                        title="Høy minnebruk",
                        status=Status.WARNING,
                        message=f"{usage_percent:.1f}% av RAM er i bruk",
                        suggestion="Lukk programmer du ikke bruker aktivt",
                        expected_benefit="Raskere systemrespons",
                        priority=Priority.MEDIUM
                    )
                else:
                    self.add_finding(
                        title="Minnebruk",
                        status=Status.OK,
                        message=f"{usage_percent:.1f}% av RAM i bruk - god margin"
                    )
            except (ValueError, TypeError, KeyError):
                pass
        
        # RAM-informasjon
        if total_ram > 0:
            ram_gb = total_ram / (1024**3)
            speed_str = f" @ {ram_speed} MHz" if ram_speed else ""
            
            details = f"{ram_gb:.0f} GB RAM{speed_str}"
            if dimm_count > 0:
                details += f" ({dimm_count} modul{'er' if dimm_count > 1 else ''})"
            
            self.add_finding(
                title="Installert minne",
                status=Status.INFO,
                message=details,
                details={'total_gb': ram_gb, 'speed_mhz': ram_speed, 'dimms': dimm_count}
            )
            
            # Anbefaling basert på mengde
            if ram_gb < 8:
                self.add_finding(
                    title="Lite RAM installert",
                    status=Status.WARNING,
                    message=f"{ram_gb:.0f} GB er lite for moderne bruk",
                    suggestion="Vurder oppgradering til minst 16 GB for bedre multitasking",
                    expected_benefit="Betydelig raskere ved flere programmer",
                    priority=Priority.MEDIUM
                )
    
    def _analyze_pagefile(self):
        """2.2 Pagefile-analyse"""
        success, pf_info = run_wmic(
            'pagefile get AllocatedBaseSize,CurrentUsage'
        )
        
        if success and pf_info:
            try:
                allocated = int(pf_info[0].get('AllocatedBaseSize', 0))
                current = int(pf_info[0].get('CurrentUsage', 0))
                
                if allocated > 0 and current > 0:
                    usage_percent = (current / allocated) * 100
                    
                    if usage_percent > 70:
                        self.add_finding(
                            title="Høy pagefile-bruk",
                            status=Status.WARNING,
                            message=f"Virtuelt minne er {usage_percent:.1f}% i bruk ({current} MB av {allocated} MB)",
                            suggestion="Systemet trenger mer fysisk RAM",
                            expected_benefit="Raskere ytelse ved å redusere disk-avhengighet",
                            priority=Priority.MEDIUM
                        )
                    else:
                        self.add_finding(
                            title="Pagefile-status",
                            status=Status.OK,
                            message=f"Virtuelt minne: {current} MB brukt av {allocated} MB"
                        )
            except (ValueError, TypeError, KeyError, IndexError):
                pass
    
    def _analyze_memory_usage(self):
        """2.3 Detaljert minnebruksanalyse"""
        # Bruk tasklist for å finne prosesser med høyt minnebruk
        success, stdout, _ = run_command('tasklist /FO CSV /NH')
        
        if not success:
            return
        
        processes = []
        for line in stdout.strip().split('\n'):
            if not line.strip():
                continue
            parts = line.strip('"').split('","')
            if len(parts) >= 5:
                name = parts[0]
                try:
                    # Fjern " K" og konverter
                    mem_str = parts[4].replace('"', '').replace(' K', '').replace(',', '').replace('.', '')
                    mem_kb = int(mem_str)
                    processes.append((name, mem_kb))
                except (ValueError, IndexError):
                    continue
        
        # Analyser for minnelekkasjer (unormalt høyt minne)
        for name, mem_kb in processes:
            mem_mb = mem_kb / 1024
            # Flagg prosesser over 2 GB som potensielle lekkasjer
            if mem_mb > 2000:
                self.add_finding(
                    title="Mulig minnelekkasje",
                    status=Status.WARNING,
                    message=f"{name} bruker {mem_mb:.0f} MB - uvanlig høyt",
                    suggestion=f"Vurder å restarte {name} for å frigjøre minne",
                    expected_benefit="Frigjør opptil flere GB RAM",
                    priority=Priority.MEDIUM
                )
    
    def _analyze_top_memory_users(self):
        """2.4 Top 10 minnebrukere"""
        success, stdout, _ = run_command('tasklist /FO CSV /NH')
        
        if not success:
            return
        
        processes = {}
        for line in stdout.strip().split('\n'):
            if not line.strip():
                continue
            parts = line.strip('"').split('","')
            if len(parts) >= 5:
                name = parts[0]
                try:
                    mem_str = parts[4].replace('"', '').replace(' K', '').replace(',', '').replace('.', '')
                    mem_kb = int(mem_str)
                    if name in processes:
                        processes[name] += mem_kb
                    else:
                        processes[name] = mem_kb
                except (ValueError, IndexError):
                    continue
        
        # Sorter og ta top 10
        sorted_procs = sorted(processes.items(), key=lambda x: x[1], reverse=True)[:10]
        
        if sorted_procs:
            top_users = []
            for name, mem_kb in sorted_procs:
                mem_mb = mem_kb / 1024
                top_users.append(f"{name}: {mem_mb:.0f} MB")
            
            self.add_finding(
                title="Topp minnebrukere",
                status=Status.INFO,
                message="Prosesser som bruker mest minne",
                details={'top_processes': sorted_procs[:10]}
            )
    
    def _analyze_superfetch(self):
        """2.5 Superfetch/SysMain-status"""
        success, stdout, _ = run_command('sc query SysMain')
        
        if success and 'RUNNING' in stdout.upper():
            self.add_finding(
                title="SysMain (Superfetch)",
                status=Status.INFO,
                message="SysMain-tjenesten kjører",
                suggestion="På SSD kan denne deaktiveres for å spare ressurser (valgfritt)",
                expected_benefit="Marginalt lavere disk- og CPU-bruk",
                priority=Priority.LOW
            )
        elif success:
            self.add_finding(
                title="SysMain (Superfetch)",
                status=Status.OK,
                message="SysMain er ikke aktiv"
            )




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 3: NETTVERKSANALYSE
# ═══════════════════════════════════════════════════════════════════════════════

class NetworkAnalyzer(BaseAnalyzer):
    """Analyserer nettverk og tilkoblinger"""
    
    # DNS-servere å teste
    DNS_SERVERS = [
        ('8.8.8.8', 'Google DNS'),
        ('1.1.1.1', 'Cloudflare DNS'),
        ('13.107.4.52', 'Microsoft'),
    ]
    
    def analyze(self) -> List[Finding]:
        """Kjører nettverksanalyse"""
        # Parallelle nettverkstester
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = {
                executor.submit(self._test_latency): 'latency',
                executor.submit(self._analyze_dns): 'dns',
            }
            
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception:
                    pass
        
        self._analyze_adapters()
        self._analyze_wifi()
        
        if not self.quick_mode:
            self._analyze_connections()
            self._analyze_hosts_file()
        
        return self.findings
    
    def _test_latency(self):
        """3.1 Latens-testing"""
        results = []
        
        for ip, name in self.DNS_SERVERS:
            success, stdout, _ = run_command(f'ping -n 4 -w 1000 {ip}')
            
            if success and stdout:
                # Parse ping-resultater
                times = re.findall(r'time[=<](\d+)ms', stdout, re.IGNORECASE)
                packet_loss = re.search(r'(\d+)%\s*(?:loss|tap)', stdout, re.IGNORECASE)
                
                if times:
                    times_int = [int(t) for t in times]
                    avg_time = sum(times_int) / len(times_int)
                    min_time = min(times_int)
                    max_time = max(times_int)
                    loss = int(packet_loss.group(1)) if packet_loss else 0
                    
                    results.append({
                        'server': name,
                        'ip': ip,
                        'avg': avg_time,
                        'min': min_time,
                        'max': max_time,
                        'loss': loss
                    })
        
        if results:
            # Analyser resultatene
            avg_latency = sum(r['avg'] for r in results) / len(results)
            total_loss = sum(r['loss'] for r in results) / len(results)
            
            if total_loss > 10:
                self.add_finding(
                    title="Pakketap oppdaget",
                    status=Status.WARNING,
                    message=f"Gjennomsnittlig {total_loss:.0f}% pakketap",
                    suggestion="Sjekk nettverkskabel/WiFi-signal, eller kontakt ISP",
                    expected_benefit="Stabil nettverksforbindelse",
                    priority=Priority.HIGH
                )
            elif avg_latency > 100:
                self.add_finding(
                    title="Høy nettverkslatens",
                    status=Status.WARNING,
                    message=f"Gjennomsnittlig latens: {avg_latency:.0f} ms",
                    suggestion="Sjekk ruter-kvalitet eller vurder kablet tilkobling",
                    expected_benefit="Raskere nettsider og lavere spillforsinkelse",
                    priority=Priority.MEDIUM
                )
            else:
                self.add_finding(
                    title="Nettverkslatens",
                    status=Status.OK,
                    message=f"God latens: {avg_latency:.0f} ms gjennomsnitt",
                    details={'results': results}
                )
        else:
            self.add_finding(
                title="Nettverkstest",
                status=Status.WARNING,
                message="Kunne ikke teste nettverksforbindelse",
                suggestion="Sjekk at du er tilkoblet internett"
            )
    
    def _analyze_dns(self):
        """3.2 DNS-analyse"""
        # Hent nåværende DNS-servere
        success, stdout, _ = run_command('ipconfig /all')
        
        dns_servers = []
        if success and stdout:
            # Finn DNS-servere i output
            dns_matches = re.findall(
                r'DNS (?:Servers|servere)[\s.]*:\s*([\d.]+)', 
                stdout, re.IGNORECASE
            )
            dns_servers = list(set(dns_matches))
        
        if dns_servers:
            self.add_finding(
                title="DNS-servere",
                status=Status.INFO,
                message=f"Konfigurerte DNS-servere: {', '.join(dns_servers)}",
                details={'dns_servers': dns_servers}
            )
            
            # Sjekk om det er trege DNS-servere
            isp_dns = True
            for dns in dns_servers:
                if dns in ['8.8.8.8', '8.8.4.4', '1.1.1.1', '1.0.0.1', '9.9.9.9']:
                    isp_dns = False
                    break
            
            if isp_dns and dns_servers:
                self.add_finding(
                    title="ISP DNS i bruk",
                    status=Status.INFO,
                    message="Du bruker din internettleverandørs DNS",
                    suggestion="Vurder å bytte til 1.1.1.1 (Cloudflare) eller 8.8.8.8 (Google) for raskere oppslag",
                    expected_benefit="Potensielt raskere nettsidelasting",
                    priority=Priority.LOW
                )
        
        # Test DNS-oppløsningstid
        test_domains = ['google.com', 'microsoft.com']
        for domain in test_domains:
            try:
                start = datetime.now()
                socket.gethostbyname(domain)
                elapsed = (datetime.now() - start).total_seconds() * 1000
                
                if elapsed > 100:
                    self.add_finding(
                        title="Treg DNS-oppløsning",
                        status=Status.WARNING,
                        message=f"DNS-oppslag for {domain} tok {elapsed:.0f} ms",
                        suggestion="Bytt til raskere DNS som 1.1.1.1 eller 8.8.8.8",
                        expected_benefit="Raskere lasting av nettsider",
                        priority=Priority.LOW
                    )
                break  # Bare test én gang
            except socket.gaierror:
                pass
    
    def _analyze_wifi(self):
        """3.3 WiFi-diagnostikk"""
        success, stdout, _ = run_command('netsh wlan show interfaces')
        
        if not success or 'not running' in stdout.lower():
            return
        
        if 'State' in stdout and 'connected' in stdout.lower():
            # Parse WiFi-info
            signal_match = re.search(r'Signal\s*:\s*(\d+)%', stdout, re.IGNORECASE)
            speed_match = re.search(r'(?:Receive|Transmit) rate.*?:\s*(\d+)', stdout)
            channel_match = re.search(r'Channel\s*:\s*(\d+)', stdout, re.IGNORECASE)
            
            if signal_match:
                signal = int(signal_match.group(1))
                
                if signal < 30:
                    self.add_finding(
                        title="Svakt WiFi-signal",
                        status=Status.WARNING,
                        message=f"Signalstyrke: {signal}% - Svært svakt",
                        suggestion="Flytt nærmere ruteren, eller bruk en WiFi-repeater/mesh",
                        expected_benefit="Raskere og mer stabil tilkobling",
                        priority=Priority.HIGH
                    )
                elif signal < 50:
                    self.add_finding(
                        title="Moderat WiFi-signal",
                        status=Status.WARNING,
                        message=f"Signalstyrke: {signal}% - Kan forbedres",
                        suggestion="Vurder å flytte nærmere ruter eller bruke kablet tilkobling",
                        expected_benefit="Mer stabil nettverkstilkobling",
                        priority=Priority.MEDIUM
                    )
                else:
                    self.add_finding(
                        title="WiFi-signal",
                        status=Status.OK,
                        message=f"Signalstyrke: {signal}% - Bra"
                    )
            
            if channel_match:
                channel = int(channel_match.group(1))
                freq = "5 GHz" if channel > 14 else "2.4 GHz"
                
                if channel <= 14:
                    self.add_finding(
                        title="WiFi-frekvens",
                        status=Status.INFO,
                        message=f"Tilkoblet på 2.4 GHz (kanal {channel})",
                        suggestion="5 GHz-båndet er ofte raskere hvis tilgjengelig",
                        expected_benefit="Potensielt høyere hastighet og mindre interferens",
                        priority=Priority.LOW
                    )
    
    def _analyze_adapters(self):
        """3.4 Nettverksadaptere"""
        success, adapters = run_wmic(
            'nic where "NetEnabled=True" get Name,NetConnectionID,Speed'
        )
        
        if success:
            active_count = len([a for a in adapters if a.get('Name')])
            if active_count > 3:
                self.add_finding(
                    title="Mange aktive nettverksadaptere",
                    status=Status.INFO,
                    message=f"{active_count} nettverksadaptere er aktive",
                    suggestion="Deaktiver ubrukte adaptere i Enhetsbehandling for renere konfig",
                    expected_benefit="Enklere nettverksfeilsøking",
                    priority=Priority.LOW
                )
    
    def _analyze_connections(self):
        """3.5 Aktive tilkoblinger"""
        success, stdout, _ = run_command('netstat -an')
        
        if not success:
            return
        
        states = defaultdict(int)
        for line in stdout.split('\n'):
            for state in ['ESTABLISHED', 'TIME_WAIT', 'CLOSE_WAIT', 'LISTENING']:
                if state in line:
                    states[state] += 1
                    break
        
        total = sum(states.values())
        
        if states['TIME_WAIT'] > 100:
            self.add_finding(
                title="Mange TIME_WAIT-tilkoblinger",
                status=Status.WARNING,
                message=f"{states['TIME_WAIT']} tilkoblinger i TIME_WAIT",
                suggestion="Kan indikere mange korte tilkoblinger - normalt for webservere",
                expected_benefit="Informasjon om nettverksaktivitet",
                priority=Priority.LOW
            )
        elif states['CLOSE_WAIT'] > 50:
            self.add_finding(
                title="Mange CLOSE_WAIT-tilkoblinger",
                status=Status.WARNING,
                message=f"{states['CLOSE_WAIT']} tilkoblinger venter på lukking",
                suggestion="Et program lukker kanskje ikke tilkoblinger ordentlig",
                expected_benefit="Identifiser problematisk programvare",
                priority=Priority.LOW
            )
        else:
            self.add_finding(
                title="Nettverkstilkoblinger",
                status=Status.OK,
                message=f"{total} aktive tilkoblinger - normalt",
                details={'states': dict(states)}
            )
    
    def _analyze_hosts_file(self):
        """3.6 Hosts-fil sjekk"""
        hosts_path = os.path.join(
            os.environ.get('SYSTEMROOT', r'C:\Windows'),
            'System32', 'drivers', 'etc', 'hosts'
        )
        
        if not os.path.exists(hosts_path):
            return
        
        try:
            with open(hosts_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
            
            # Tell linjer som ikke er kommentarer eller blanke
            custom_entries = [
                line.strip() for line in content.split('\n')
                if line.strip() and not line.strip().startswith('#')
            ]
            
            if len(custom_entries) > 5:
                self.add_finding(
                    title="Modifisert hosts-fil",
                    status=Status.INFO,
                    message=f"Hosts-filen har {len(custom_entries)} egendefinerte oppføringer",
                    suggestion="Verifiser at disse er tilsiktet - kan påvirke nettsider",
                    priority=Priority.LOW,
                    details={'entries': custom_entries[:10]}
                )
            elif custom_entries:
                self.add_finding(
                    title="Hosts-fil",
                    status=Status.OK,
                    message=f"{len(custom_entries)} egendefinerte oppføringer"
                )
        except (IOError, PermissionError):
            pass




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 4: OPPSTART & BOOT-ANALYSE
# ═══════════════════════════════════════════════════════════════════════════════

class BootAnalyzer(BaseAnalyzer):
    """Analyserer oppstartstid og oppstartsprogrammer"""
    
    # Registry-stier for oppstartsprogrammer
    STARTUP_REG_PATHS = [
        (winreg.HKEY_CURRENT_USER if WINREG_AVAILABLE else None, 
         r'Software\Microsoft\Windows\CurrentVersion\Run', 'Bruker Run'),
        (winreg.HKEY_LOCAL_MACHINE if WINREG_AVAILABLE else None,
         r'Software\Microsoft\Windows\CurrentVersion\Run', 'System Run'),
        (winreg.HKEY_LOCAL_MACHINE if WINREG_AVAILABLE else None,
         r'Software\Wow6432Node\Microsoft\Windows\CurrentVersion\Run', 'System Run32'),
    ]
    
    def analyze(self) -> List[Finding]:
        """Kjører oppstartsanalyse"""
        self._analyze_boot_time()
        self._analyze_startup_programs()
        self._analyze_fast_boot()
        
        if not self.quick_mode:
            self._analyze_auto_services()
            self._analyze_boot_config()
        
        return self.findings
    
    def _analyze_boot_time(self):
        """4.1 Boot-tidsmåling"""
        # Prøv å hente BIOS-tid fra Event Log
        ps_cmd = '''
        try {
            $bios = Get-WinEvent -FilterHashtable @{LogName='System';ID=12} -MaxEvents 1 -ErrorAction SilentlyContinue
            $boot = Get-WinEvent -FilterHashtable @{LogName='System';ID=6005} -MaxEvents 1 -ErrorAction SilentlyContinue
            if ($bios -and $boot) {
                $diff = ($boot.TimeCreated - $bios.TimeCreated).TotalSeconds
                Write-Output "BootTime:$diff"
            }
        } catch {}
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and 'BootTime:' in stdout:
            try:
                boot_seconds = float(stdout.split('BootTime:')[1].strip())
                
                if boot_seconds > 120:
                    self.add_finding(
                        title="Treg oppstart",
                        status=Status.WARNING,
                        message=f"Oppstartstid: ~{boot_seconds:.0f} sekunder",
                        suggestion="Reduser oppstartsprogrammer, eller oppgrader til SSD",
                        expected_benefit="30-50% raskere oppstart mulig",
                        priority=Priority.MEDIUM
                    )
                elif boot_seconds > 60:
                    self.add_finding(
                        title="Moderat oppstartstid",
                        status=Status.INFO,
                        message=f"Oppstartstid: ~{boot_seconds:.0f} sekunder",
                        suggestion="Kan forbedres ved å redusere oppstartsprogrammer",
                        expected_benefit="Raskere tilgang til skrivebordet",
                        priority=Priority.LOW
                    )
                else:
                    self.add_finding(
                        title="Oppstartstid",
                        status=Status.OK,
                        message=f"Rask oppstart: ~{boot_seconds:.0f} sekunder"
                    )
            except (ValueError, IndexError):
                pass
        
        # Hent siste oppstartstidspunkt
        success, stdout, _ = run_command('systeminfo')
        if success:
            boot_match = re.search(
                r'System Boot Time:\s*(.+?)(?:\n|$)', 
                stdout, re.IGNORECASE
            )
            if boot_match:
                self.add_finding(
                    title="Siste oppstart",
                    status=Status.INFO,
                    message=f"Systemet startet: {boot_match.group(1).strip()}"
                )
    
    def _analyze_startup_programs(self):
        """4.2 Oppstartsprogrammer"""
        startup_items = []
        
        # Registry-baserte oppstartsprogrammer
        for hive, path, source in self.STARTUP_REG_PATHS:
            if hive is None:
                continue
            items = enum_registry_values(hive, path)
            for name, value in items:
                startup_items.append({
                    'name': name,
                    'path': str(value),
                    'source': source
                })
        
        # Startup-mapper
        startup_folders = [
            os.path.join(os.environ.get('APPDATA', ''), 
                        r'Microsoft\Windows\Start Menu\Programs\Startup'),
            r'C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Startup',
        ]
        
        for folder in startup_folders:
            if os.path.exists(folder):
                try:
                    for item in os.listdir(folder):
                        if not item.startswith('.'):
                            startup_items.append({
                                'name': item,
                                'path': os.path.join(folder, item),
                                'source': 'Startup-mappe'
                            })
                except (PermissionError, OSError):
                    continue
        
        # Analyser antall
        if len(startup_items) > 15:
            self.add_finding(
                title="Mange oppstartsprogrammer",
                status=Status.WARNING,
                message=f"{len(startup_items)} programmer starter automatisk",
                suggestion="Åpne Oppgavebehandling > Oppstart og deaktiver unødvendige",
                expected_benefit="15-30 sekunder raskere oppstart",
                priority=Priority.HIGH,
                details={'startup_items': startup_items[:20]}
            )
        elif len(startup_items) > 8:
            self.add_finding(
                title="Flere oppstartsprogrammer",
                status=Status.INFO,
                message=f"{len(startup_items)} programmer starter automatisk",
                suggestion="Vurder å deaktivere programmer du ikke trenger ved oppstart",
                expected_benefit="Potensielt raskere oppstart",
                priority=Priority.LOW,
                details={'startup_items': startup_items}
            )
        else:
            self.add_finding(
                title="Oppstartsprogrammer",
                status=Status.OK,
                message=f"{len(startup_items)} oppstartsprogrammer - greit antall"
            )
    
    def _analyze_fast_boot(self):
        """4.3 Fast Boot status"""
        success, value = get_registry_value(
            winreg.HKEY_LOCAL_MACHINE if WINREG_AVAILABLE else 0,
            r'SYSTEM\CurrentControlSet\Control\Session Manager\Power',
            'HiberbootEnabled'
        )
        
        if success:
            if value == 1:
                self.add_finding(
                    title="Hurtig oppstart aktivert",
                    status=Status.INFO,
                    message="Windows Fast Boot er på",
                    suggestion="Ved problemer, prøv full omstart med Shift+Avslutting",
                    expected_benefit="Hurtigere oppstart, men kan skjule problemer",
                    priority=Priority.LOW
                )
            else:
                self.add_finding(
                    title="Hurtig oppstart",
                    status=Status.OK,
                    message="Fast Boot er deaktivert - ren oppstart hver gang"
                )
    
    def _analyze_auto_services(self):
        """4.4 Tjenester med Auto-start"""
        success, services = run_wmic(
            "service where StartMode='Auto' get Name,DisplayName,State"
        )
        
        if not success:
            return
        
        # Tell tredjeparts auto-start tjenester
        third_party = []
        ms_services = []
        
        for svc in services:
            name = svc.get('Name', '')
            display = svc.get('DisplayName', '')
            
            # Grovt skille mellom MS og tredjepart
            if any(ms in display.lower() for ms in ['microsoft', 'windows', 'defender']):
                ms_services.append(name)
            else:
                third_party.append({'name': name, 'display': display})
        
        if len(third_party) > 20:
            self.add_finding(
                title="Mange tredjeparts tjenester",
                status=Status.INFO,
                message=f"{len(third_party)} tredjeparts tjenester starter automatisk",
                suggestion="Vurder å sette unødvendige til 'Manuell' i services.msc",
                expected_benefit="Raskere oppstart og lavere ressursbruk",
                priority=Priority.LOW,
                details={'services': third_party[:15]}
            )
    
    def _analyze_boot_config(self):
        """4.5 Boot-konfigurasjon"""
        success, stdout, _ = run_command('bcdedit /enum ACTIVE')
        
        if success and stdout:
            if 'timeout' in stdout.lower():
                timeout_match = re.search(r'timeout\s+(\d+)', stdout, re.IGNORECASE)
                if timeout_match:
                    timeout = int(timeout_match.group(1))
                    if timeout > 5:
                        self.add_finding(
                            title="Lang boot-meny timeout",
                            status=Status.INFO,
                            message=f"Boot-menyen venter {timeout} sekunder",
                            suggestion="Kan reduseres hvis du kun har ett OS",
                            expected_benefit=f"Spar {timeout-3} sekunder ved oppstart",
                            priority=Priority.LOW
                        )
            
            self.add_finding(
                title="Boot-konfigurasjon",
                status=Status.OK,
                message="Boot-konfigurasjon er lesbar"
            )




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 5: WINDOWS BLOAT & TELEMETRI
# ═══════════════════════════════════════════════════════════════════════════════

class BloatwareScanner(BaseAnalyzer):
    """Skanner for ubrukte Windows-apper og telemetri"""
    
    # Liste over vanlige "bloatware"-apper
    BLOATWARE_APPS = [
        ('Microsoft.549981C3F5F10', 'Cortana'),
        ('Microsoft.XboxApp', 'Xbox Console Companion'),
        ('Microsoft.XboxGameOverlay', 'Xbox Game Bar'),
        ('Microsoft.XboxGamingOverlay', 'Xbox Gaming Overlay'),
        ('Microsoft.XboxIdentityProvider', 'Xbox Identity'),
        ('Microsoft.WindowsFeedbackHub', 'Feedback Hub'),
        ('Microsoft.MixedReality.Portal', 'Mixed Reality Portal'),
        ('Microsoft.3DBuilder', '3D Builder'),
        ('Microsoft.Microsoft3DViewer', '3D Viewer'),
        ('Microsoft.Print3D', '3D Print'),
        ('Microsoft.ZuneMusic', 'Groove Music'),
        ('Microsoft.ZuneVideo', 'Movies & TV'),
        ('Microsoft.MicrosoftSolitaireCollection', 'Solitaire Collection'),
        ('Microsoft.BingNews', 'Microsoft News'),
        ('Microsoft.BingWeather', 'Microsoft Weather'),
        ('Microsoft.GetHelp', 'Get Help'),
        ('Microsoft.Getstarted', 'Tips'),
        ('Microsoft.People', 'People'),
        ('Microsoft.SkypeApp', 'Skype'),
        ('Clipchamp.Clipchamp', 'Clipchamp'),
        ('Microsoft.Todos', 'Microsoft To Do'),
        ('Microsoft.PowerAutomateDesktop', 'Power Automate'),
        ('Microsoft.BingSearch', 'Bing Search'),
    ]
    
    TELEMETRY_SERVICES = [
        ('DiagTrack', 'Connected User Experiences and Telemetry'),
        ('dmwappushservice', 'Device Management WAP Push'),
        ('WerSvc', 'Windows Error Reporting'),
    ]
    
    def analyze(self) -> List[Finding]:
        """Kjører bloatware-skanning"""
        self._scan_preinstalled_apps()
        self._check_telemetry_services()
        self._check_background_apps()
        
        if not self.quick_mode:
            self._check_onedrive()
            self._check_widgets()
        
        return self.findings
    
    def _scan_preinstalled_apps(self):
        """5.1 Forhåndsinstallerte apper"""
        ps_cmd = 'Get-AppxPackage | Select-Object Name | ConvertTo-Json'
        success, stdout, _ = run_powershell(ps_cmd, timeout=60)
        
        installed_bloat = []
        
        if success and stdout.strip():
            try:
                apps = json.loads(stdout)
                if isinstance(apps, dict):
                    apps = [apps]
                
                installed_names = [app.get('Name', '') for app in apps]
                
                for app_id, friendly_name in self.BLOATWARE_APPS:
                    for installed in installed_names:
                        if app_id.lower() in installed.lower():
                            installed_bloat.append(friendly_name)
                            break
            except json.JSONDecodeError:
                pass
        
        if len(installed_bloat) > 5:
            self.add_finding(
                title="Forhåndsinstallerte apper",
                status=Status.INFO,
                message=f"{len(installed_bloat)} potensielt unødvendige apper funnet",
                suggestion="Avinstaller via Innstillinger > Apper hvis du ikke bruker dem",
                expected_benefit="Frigjør diskplass og reduserer bakgrunnsaktivitet",
                priority=Priority.LOW,
                details={'apps': installed_bloat}
            )
        elif installed_bloat:
            self.add_finding(
                title="Forhåndsinstallerte apper",
                status=Status.OK,
                message=f"Få ubrukte apper installert ({len(installed_bloat)})"
            )
    
    def _check_telemetry_services(self):
        """5.2 Telemetri-tjenester"""
        running_telemetry = []
        
        for service_name, display_name in self.TELEMETRY_SERVICES:
            success, stdout, _ = run_command(f'sc query {service_name}')
            
            if success and 'RUNNING' in stdout.upper():
                running_telemetry.append(display_name)
        
        if running_telemetry:
            self.add_finding(
                title="Telemetri-tjenester aktive",
                status=Status.INFO,
                message=f"{len(running_telemetry)} telemetri-relaterte tjenester kjører",
                suggestion="Kan begrenses via Innstillinger > Personvern > Diagnostikk",
                expected_benefit="Redusert datainnsamling og marginalt lavere ressursbruk",
                priority=Priority.LOW,
                details={'services': running_telemetry}
            )
    
    def _check_background_apps(self):
        """5.3 Bakgrunnsapper"""
        success, value = get_registry_value(
            winreg.HKEY_CURRENT_USER if WINREG_AVAILABLE else 0,
            r'Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications',
            'GlobalUserDisabled'
        )
        
        if success and value == 0:
            # Bakgrunnsapper er tillatt - sjekk hvor mange
            ps_cmd = r'''
            Get-ChildItem "HKCU:\Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications" | 
            Where-Object { (Get-ItemProperty $_.PSPath).Disabled -ne 1 } | 
            Measure-Object | Select-Object -ExpandProperty Count
            '''
            success2, stdout, _ = run_powershell(ps_cmd)
            
            try:
                count = int(stdout.strip())
                if count > 20:
                    self.add_finding(
                        title="Mange bakgrunnsapper",
                        status=Status.INFO,
                        message=f"{count} apper har tillatelse til å kjøre i bakgrunnen",
                        suggestion="Gå til Innstillinger > Personvern > Bakgrunnsapper",
                        expected_benefit="Lavere strømforbruk og bedre ytelse",
                        priority=Priority.LOW
                    )
            except (ValueError, AttributeError):
                pass
    
    def _check_onedrive(self):
        """5.4 OneDrive-integrasjon"""
        # Sjekk om OneDrive kjører
        success, stdout, _ = run_command('tasklist /FI "IMAGENAME eq OneDrive.exe"')
        
        if success and 'OneDrive.exe' in stdout:
            self.add_finding(
                title="OneDrive aktiv",
                status=Status.INFO,
                message="OneDrive kjører og synkroniserer filer",
                suggestion="Hvis ubrukt, kan OneDrive avsluttes for å spare ressurser",
                expected_benefit="Lavere CPU- og nettverksbruk hvis ikke i bruk",
                priority=Priority.LOW
            )
    
    def _check_widgets(self):
        """5.5 Widgets/News Interests"""
        # Sjekk om Widgets-prosessen kjører
        success, stdout, _ = run_command('tasklist /FI "IMAGENAME eq Widgets.exe"')
        
        if success and 'Widgets.exe' in stdout:
            self.add_finding(
                title="Widgets aktiv",
                status=Status.INFO,
                message="Windows Widgets kjører i bakgrunnen",
                suggestion="Høyreklikk oppgavelinjen for å deaktivere Widgets",
                expected_benefit="Lavere minnebruk og færre distraksjoner",
                priority=Priority.LOW
            )


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 6: PROSESSOR & TERMISK
# ═══════════════════════════════════════════════════════════════════════════════

class CPUAnalyzer(BaseAnalyzer):
    """Analyserer CPU-ytelse og temperatur"""
    
    def analyze(self) -> List[Finding]:
        """Kjører CPU-analyse"""
        self._get_cpu_info()
        self._analyze_cpu_usage()
        self._check_power_plan()
        
        if not self.quick_mode:
            self._check_temperature()
        
        return self.findings
    
    def _get_cpu_info(self):
        """6.1 CPU-informasjon"""
        success, cpus = run_wmic('cpu get Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed')
        
        if success and cpus:
            cpu = cpus[0]
            name = cpu.get('Name', 'Ukjent CPU').strip()
            cores = cpu.get('NumberOfCores', 'N/A')
            threads = cpu.get('NumberOfLogicalProcessors', 'N/A')
            speed = cpu.get('MaxClockSpeed', 'N/A')
            
            speed_ghz = f"{int(speed)/1000:.2f} GHz" if speed and speed != 'N/A' else 'N/A'
            
            self.add_finding(
                title="Prosessor",
                status=Status.INFO,
                message=f"{name}",
                details={
                    'name': name,
                    'cores': cores,
                    'threads': threads,
                    'speed': speed_ghz
                }
            )
            
            self.add_finding(
                title="CPU-konfigurasjon",
                status=Status.OK,
                message=f"{cores} kjerner, {threads} tråder @ {speed_ghz}"
            )
    
    def _analyze_cpu_usage(self):
        """6.2 CPU-belastning"""
        # Hent nåværende CPU-bruk
        ps_cmd = '''
        $cpu = Get-WmiObject Win32_Processor | Select-Object LoadPercentage
        $cpu.LoadPercentage
        '''
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and stdout.strip():
            try:
                cpu_load = int(stdout.strip())
                
                if cpu_load > 90:
                    self.add_finding(
                        title="Svært høy CPU-belastning",
                        status=Status.WARNING,
                        message=f"CPU er på {cpu_load}% - systemet er under press",
                        suggestion="Sjekk Oppgavebehandling for prosesser med høy CPU-bruk",
                        expected_benefit="Raskere systemrespons",
                        priority=Priority.HIGH
                    )
                elif cpu_load > 70:
                    self.add_finding(
                        title="Høy CPU-belastning",
                        status=Status.INFO,
                        message=f"CPU er på {cpu_load}%",
                        suggestion="Normalt ved tung bruk, men sjekk om noe bruker unødvendig mye",
                        priority=Priority.LOW
                    )
                else:
                    self.add_finding(
                        title="CPU-belastning",
                        status=Status.OK,
                        message=f"CPU-bruk: {cpu_load}% - normal"
                    )
            except ValueError:
                pass
        
        # Finn prosesser med høyest CPU
        success, stdout, _ = run_command(
            'wmic path Win32_PerfFormattedData_PerfProc_Process get Name,PercentProcessorTime'
        )
        
        if success and stdout:
            lines = [l.strip() for l in stdout.split('\n') if l.strip()]
            processes = []
            
            for line in lines[1:]:  # Skip header
                parts = line.rsplit(None, 1)
                if len(parts) == 2:
                    try:
                        name = parts[0]
                        cpu_pct = int(parts[1])
                        if cpu_pct > 0 and name not in ['Idle', '_Total']:
                            processes.append((name, cpu_pct))
                    except ValueError:
                        continue
            
            processes.sort(key=lambda x: x[1], reverse=True)
            
            if processes and processes[0][1] > 50:
                top_proc = processes[0]
                self.add_finding(
                    title="Høy CPU-bruk av prosess",
                    status=Status.WARNING,
                    message=f"{top_proc[0]} bruker {top_proc[1]}% CPU",
                    suggestion=f"Vurder om {top_proc[0]} kjører som forventet",
                    expected_benefit="Identifiser og løs ytelsesproblem",
                    priority=Priority.MEDIUM
                )
    
    def _check_power_plan(self):
        """6.4 Strømplan-analyse"""
        success, stdout, _ = run_command('powercfg /getactivescheme')
        
        if success and stdout:
            if 'Balanced' in stdout or 'Balansert' in stdout:
                self.add_finding(
                    title="Strømplan: Balansert",
                    status=Status.INFO,
                    message="Balansert strømplan er aktiv",
                    suggestion="'Høy ytelse' gir maksimal kraft på stasjonære PC-er",
                    expected_benefit="Potensielt bedre ytelse, men høyere strømforbruk",
                    priority=Priority.LOW
                )
            elif 'High performance' in stdout or 'Høy ytelse' in stdout:
                self.add_finding(
                    title="Strømplan: Høy ytelse",
                    status=Status.OK,
                    message="Høy ytelse strømplan er aktiv - maksimal kraft"
                )
            elif 'Power saver' in stdout or 'Strømsparer' in stdout:
                self.add_finding(
                    title="Strømplan: Strømsparer",
                    status=Status.WARNING,
                    message="Strømsparermodus er aktiv - redusert ytelse",
                    suggestion="Bytt til Balansert eller Høy ytelse for bedre respons",
                    expected_benefit="Merkbart raskere PC",
                    priority=Priority.MEDIUM
                )
    
    def _check_temperature(self):
        """6.3 & 6.5 Temperatur og throttling"""
        # Prøv WMI for temperatur (krever ofte admin)
        ps_cmd = '''
        try {
            $temp = Get-WmiObject MSAcpi_ThermalZoneTemperature -Namespace "root/wmi" -ErrorAction Stop
            $kelvin = $temp.CurrentTemperature / 10
            $celsius = $kelvin - 273.15
            Write-Output "Temp:$celsius"
        } catch {
            Write-Output "NoAccess"
        }
        '''
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and 'Temp:' in stdout:
            try:
                temp = float(stdout.split('Temp:')[1].strip())
                
                if temp > 85:
                    self.add_finding(
                        title="Høy CPU-temperatur!",
                        status=Status.CRITICAL,
                        message=f"Temperatur: {temp:.0f}°C - Kritisk høyt!",
                        suggestion="Sjekk kjøling, rengjør støv, eller bytt kjølepasta",
                        expected_benefit="Unngår thermal throttling og skade",
                        priority=Priority.HIGH
                    )
                elif temp > 70:
                    self.add_finding(
                        title="Moderat CPU-temperatur",
                        status=Status.WARNING,
                        message=f"Temperatur: {temp:.0f}°C - Noe høyt",
                        suggestion="Vurder å forbedre luftstrøm i kabinettet",
                        expected_benefit="Bedre langsiktig stabilitet",
                        priority=Priority.LOW
                    )
                else:
                    self.add_finding(
                        title="CPU-temperatur",
                        status=Status.OK,
                        message=f"Temperatur: {temp:.0f}°C - Normal"
                    )
            except (ValueError, IndexError):
                pass
        elif 'NoAccess' in stdout:
            self.add_finding(
                title="Temperaturavlesning",
                status=Status.INFO,
                message="Krever administrator for å lese temperatur"
            )




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 7: SYSTEMINTEGRITET
# ═══════════════════════════════════════════════════════════════════════════════

class IntegrityChecker(BaseAnalyzer):
    """Sjekker systemintegritet og hendelseslogger"""
    
    def analyze(self) -> List[Finding]:
        """Kjører integritetssjekk"""
        self._check_windows_update()
        self._check_activation()
        
        if not self.quick_mode:
            self._analyze_event_log()
            self._check_system_files()
        
        return self.findings
    
    def _check_windows_update(self):
        """7.1 Windows Update status"""
        # Sjekk sist installerte oppdatering
        ps_cmd = '''
        try {
            $session = New-Object -ComObject Microsoft.Update.Session
            $searcher = $session.CreateUpdateSearcher()
            $history = $searcher.GetTotalHistoryCount()
            if ($history -gt 0) {
                $latest = $searcher.QueryHistory(0, 1) | Select-Object Date, Title
                Write-Output "LastUpdate:$($latest.Date)|$($latest.Title)"
            }
        } catch {}
        
        # Sjekk ventende oppdateringer
        try {
            $updates = (New-Object -ComObject Microsoft.Update.AutoUpdate).Results
            Write-Output "LastCheck:$($updates.LastSearchSuccessDate)"
        } catch {}
        '''
        
        success, stdout, _ = run_powershell(ps_cmd, timeout=60)
        
        if success and stdout:
            if 'LastUpdate:' in stdout:
                try:
                    update_info = stdout.split('LastUpdate:')[1].split('\n')[0]
                    parts = update_info.split('|')
                    if len(parts) >= 1:
                        date_str = parts[0].strip()
                        self.add_finding(
                            title="Siste Windows-oppdatering",
                            status=Status.INFO,
                            message=f"Sist oppdatert: {date_str}"
                        )
                except (IndexError, ValueError):
                    pass
        
        # Enkel sjekk via kommandolinje
        success, stdout, _ = run_command(
            'wmic qfe list brief /format:table'
        )
        
        if success and stdout:
            # Tell antall oppdateringer
            lines = [l for l in stdout.split('\n') if l.strip() and 'KB' in l]
            
            self.add_finding(
                title="Installerte oppdateringer",
                status=Status.INFO,
                message=f"{len(lines)} Windows-oppdateringer installert"
            )
    
    def _analyze_event_log(self):
        """7.2 Event Log analyse"""
        # Sjekk for kritiske hendelser siste 24 timer
        ps_cmd = '''
        $yesterday = (Get-Date).AddHours(-24)
        $critical = Get-WinEvent -FilterHashtable @{LogName='System';Level=1;StartTime=$yesterday} -MaxEvents 10 -ErrorAction SilentlyContinue | Measure-Object | Select-Object -ExpandProperty Count
        $errors = Get-WinEvent -FilterHashtable @{LogName='System';Level=2;StartTime=$yesterday} -MaxEvents 50 -ErrorAction SilentlyContinue | Measure-Object | Select-Object -ExpandProperty Count
        Write-Output "Critical:$critical|Errors:$errors"
        '''
        
        success, stdout, _ = run_powershell(ps_cmd, timeout=30)
        
        if success and stdout:
            try:
                parts = stdout.strip().split('|')
                critical = int(parts[0].split(':')[1])
                errors = int(parts[1].split(':')[1])
                
                if critical > 0:
                    self.add_finding(
                        title="Kritiske systemhendelser",
                        status=Status.CRITICAL,
                        message=f"{critical} kritiske hendelser siste 24 timer",
                        suggestion="Åpne Event Viewer for å undersøke nærmere",
                        expected_benefit="Identifiser og løs alvorlige problemer",
                        priority=Priority.HIGH
                    )
                elif errors > 20:
                    self.add_finding(
                        title="Mange systemfeil",
                        status=Status.WARNING,
                        message=f"{errors} feilhendelser siste 24 timer",
                        suggestion="Sjekk Event Viewer > Windows-logger > System",
                        expected_benefit="Oppdag potensielle problemer",
                        priority=Priority.MEDIUM
                    )
                else:
                    self.add_finding(
                        title="Systemhendelser",
                        status=Status.OK,
                        message=f"Få feil i hendelsesloggen ({errors} siste 24t)"
                    )
            except (ValueError, IndexError):
                pass
    
    def _check_system_files(self):
        """7.3 & 7.4 Systemfiler-integritet hint"""
        # Vi kjører ikke SFC/DISM automatisk - bare gir hint
        self.add_finding(
            title="Systemfilverifisering",
            status=Status.INFO,
            message="For full sjekk: Kjør 'sfc /scannow' som administrator",
            suggestion="Ved problemer: Kjør 'DISM /Online /Cleanup-Image /RestoreHealth'",
            expected_benefit="Reparerer korrupte systemfiler"
        )
    
    def _check_activation(self):
        """7.5 Windows-aktivering"""
        success, stdout, _ = run_command('slmgr /xpr', timeout=10)
        
        # slmgr åpner ofte en popup, så prøv via WMI
        success, stdout, _ = run_command(
            'wmic path softwarelicensingservice get OA3xOriginalProductKey'
        )
        
        ps_cmd = '''
        (Get-CimInstance -ClassName SoftwareLicensingProduct | 
         Where-Object { $_.PartialProductKey -and $_.Name -like "*Windows*" } | 
         Select-Object -First 1 LicenseStatus).LicenseStatus
        '''
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and stdout.strip():
            try:
                status = int(stdout.strip())
                if status == 1:
                    self.add_finding(
                        title="Windows-aktivering",
                        status=Status.OK,
                        message="Windows er aktivert"
                    )
                else:
                    self.add_finding(
                        title="Windows ikke aktivert",
                        status=Status.WARNING,
                        message="Windows er ikke aktivert",
                        suggestion="Aktiver Windows via Innstillinger > Oppdatering og sikkerhet",
                        expected_benefit="Full funksjonalitet og personalisering",
                        priority=Priority.MEDIUM
                    )
            except ValueError:
                pass


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 8: SIKKERHET
# ═══════════════════════════════════════════════════════════════════════════════

class SecurityAuditor(BaseAnalyzer):
    """Utfører sikkerhetsrevisjon"""
    
    def analyze(self) -> List[Finding]:
        """Kjører sikkerhetsrevisjon"""
        self._check_defender()
        self._check_firewall()
        self._check_uac()
        
        if not self.quick_mode:
            self._check_bitlocker()
            self._check_user_accounts()
            self._check_autologon()
            self._check_rdp()
            self._check_third_party_av()
        
        return self.findings
    
    def _check_defender(self):
        """8.1 Windows Defender status"""
        ps_cmd = '''
        try {
            $status = Get-MpComputerStatus
            $rt = $status.RealTimeProtectionEnabled
            $sigAge = $status.AntivirusSignatureAge
            $lastScan = $status.QuickScanEndTime
            Write-Output "RT:$rt|SigAge:$sigAge|LastScan:$lastScan"
        } catch {
            Write-Output "Error"
        }
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and 'RT:' in stdout:
            parts = stdout.strip().split('|')
            
            # Parse verdier
            rt_enabled = 'True' in parts[0]
            sig_age = 0
            try:
                sig_age = int(parts[1].split(':')[1])
            except (ValueError, IndexError):
                pass
            
            if not rt_enabled:
                self.add_finding(
                    title="Defender sanntidsbeskyttelse AV",
                    status=Status.CRITICAL,
                    message="Sanntidsbeskyttelse er deaktivert!",
                    suggestion="Aktiver via Innstillinger > Windows-sikkerhet > Virusbeskyttelse",
                    expected_benefit="Beskyttelse mot skadelig programvare",
                    priority=Priority.CRITICAL
                )
            elif sig_age > 7:
                self.add_finding(
                    title="Utdaterte Defender-definisjoner",
                    status=Status.WARNING,
                    message=f"Virusdefinisjoner er {sig_age} dager gamle",
                    suggestion="Kjør Windows Update for å oppdatere definisjoner",
                    expected_benefit="Beskyttelse mot nye trusler",
                    priority=Priority.HIGH
                )
            else:
                self.add_finding(
                    title="Windows Defender",
                    status=Status.OK,
                    message="Sanntidsbeskyttelse er aktiv og oppdatert"
                )
        elif 'Error' in stdout:
            # Kan bety tredjeparts AV
            self.add_finding(
                title="Windows Defender",
                status=Status.INFO,
                message="Kunne ikke lese Defender-status - mulig tredjeparts AV"
            )
    
    def _check_firewall(self):
        """8.2 Brannmur-status"""
        success, stdout, _ = run_command('netsh advfirewall show allprofiles state')
        
        if success and stdout:
            profiles = {'Domain': False, 'Private': False, 'Public': False}
            
            current_profile = None
            for line in stdout.split('\n'):
                if 'Profile' in line:
                    for p in profiles.keys():
                        if p in line:
                            current_profile = p
                            break
                elif 'State' in line and current_profile:
                    if 'ON' in line.upper():
                        profiles[current_profile] = True
            
            disabled = [p for p, enabled in profiles.items() if not enabled]
            
            if disabled:
                self.add_finding(
                    title="Brannmur delvis deaktivert",
                    status=Status.WARNING,
                    message=f"Brannmur er av for: {', '.join(disabled)}",
                    suggestion="Aktiver via Kontrollpanel > Windows Defender-brannmur",
                    expected_benefit="Bedre beskyttelse mot nettverksangrep",
                    priority=Priority.HIGH
                )
            else:
                self.add_finding(
                    title="Windows-brannmur",
                    status=Status.OK,
                    message="Brannmur er aktivert for alle profiler"
                )
    
    def _check_uac(self):
        """8.4 UAC-nivå"""
        success, value = get_registry_value(
            winreg.HKEY_LOCAL_MACHINE if WINREG_AVAILABLE else 0,
            r'SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System',
            'EnableLUA'
        )
        
        if success:
            if value == 0:
                self.add_finding(
                    title="UAC er DEAKTIVERT",
                    status=Status.CRITICAL,
                    message="User Account Control er helt avslått",
                    suggestion="Aktiver UAC via Kontrollpanel > Brukerkontoer",
                    expected_benefit="Betydelig bedre sikkerhet mot uautoriserte endringer",
                    priority=Priority.CRITICAL
                )
            else:
                # Sjekk UAC-nivå
                success2, consent = get_registry_value(
                    winreg.HKEY_LOCAL_MACHINE if WINREG_AVAILABLE else 0,
                    r'SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System',
                    'ConsentPromptBehaviorAdmin'
                )
                
                if success2 and consent == 0:
                    self.add_finding(
                        title="UAC på lavt nivå",
                        status=Status.WARNING,
                        message="UAC varsler ikke ved programendringer",
                        suggestion="Øk UAC-nivå via Kontrollpanel for bedre sikkerhet",
                        priority=Priority.MEDIUM
                    )
                else:
                    self.add_finding(
                        title="UAC-status",
                        status=Status.OK,
                        message="User Account Control er aktivert"
                    )
    
    def _check_bitlocker(self):
        """8.5 BitLocker-status"""
        success, stdout, _ = run_command('manage-bde -status C:')
        
        if success and stdout:
            if 'Fully Encrypted' in stdout or 'Fullstendig kryptert' in stdout:
                self.add_finding(
                    title="BitLocker",
                    status=Status.OK,
                    message="Systemdisken er kryptert med BitLocker"
                )
            elif 'Protection Off' in stdout or 'Beskyttelse av' in stdout:
                self.add_finding(
                    title="BitLocker deaktivert",
                    status=Status.INFO,
                    message="Systemdisken er ikke kryptert",
                    suggestion="Vurder å aktivere BitLocker for databeskyttelse",
                    expected_benefit="Beskytter data hvis PC-en blir stjålet",
                    priority=Priority.LOW
                )
    
    def _check_user_accounts(self):
        """8.6 Brukerkontoer"""
        success, stdout, _ = run_command('net user')
        
        if success and stdout:
            # Sjekk for gjestekonto
            if 'Guest' in stdout:
                success2, stdout2, _ = run_command('net user Guest')
                if success2 and 'Account active               Yes' in stdout2:
                    self.add_finding(
                        title="Gjestekonto aktiv",
                        status=Status.WARNING,
                        message="Gjestekontoen er aktivert",
                        suggestion="Deaktiver med 'net user Guest /active:no'",
                        expected_benefit="Forhindrer uautorisert tilgang",
                        priority=Priority.MEDIUM
                    )
        
        # Tell administratorkontoer
        success, stdout, _ = run_command('net localgroup Administrators')
        
        if success and stdout:
            # Parse medlemmer
            lines = stdout.split('---')[1].split('The command')[0] if '---' in stdout else []
            if isinstance(lines, str):
                admins = [l.strip() for l in lines.split('\n') if l.strip()]
                if len(admins) > 3:
                    self.add_finding(
                        title="Mange administratorkontoer",
                        status=Status.INFO,
                        message=f"{len(admins)} brukere har administratorrettigheter",
                        suggestion="Begrens admin-tilgang til kun nødvendige brukere",
                        priority=Priority.LOW
                    )
    
    def _check_autologon(self):
        """8.7 Automatisk pålogging"""
        success, value = get_registry_value(
            winreg.HKEY_LOCAL_MACHINE if WINREG_AVAILABLE else 0,
            r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon',
            'AutoAdminLogon'
        )
        
        if success and value == '1':
            self.add_finding(
                title="Automatisk pålogging aktivert",
                status=Status.WARNING,
                message="PC-en logger på automatisk uten passord",
                suggestion="Deaktiver i Registry eller Netplwiz hvis sikkerhet er viktig",
                expected_benefit="Forhindrer uautorisert fysisk tilgang",
                priority=Priority.MEDIUM
            )
    
    def _check_rdp(self):
        """8.8 Remote Desktop status"""
        success, value = get_registry_value(
            winreg.HKEY_LOCAL_MACHINE if WINREG_AVAILABLE else 0,
            r'SYSTEM\CurrentControlSet\Control\Terminal Server',
            'fDenyTSConnections'
        )
        
        if success and value == 0:
            self.add_finding(
                title="Remote Desktop aktivert",
                status=Status.INFO,
                message="Fjernskrivebord er tillatt",
                suggestion="Verifiser at dette er tilsiktet og at brannmur er riktig konfigurert",
                expected_benefit="Sikkerhetsvurdering",
                priority=Priority.LOW
            )
    
    def _check_third_party_av(self):
        """8.3 Tredjeparts antivirus"""
        ps_cmd = '''
        Get-CimInstance -Namespace "root/SecurityCenter2" -ClassName AntiVirusProduct | 
        Select-Object displayName | ConvertTo-Json
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and stdout.strip():
            try:
                av_products = json.loads(stdout)
                if isinstance(av_products, dict):
                    av_products = [av_products]
                
                av_names = [av.get('displayName', '') for av in av_products if av.get('displayName')]
                
                # Fjern Windows Defender fra listen
                third_party = [av for av in av_names if 'Windows Defender' not in av and 'Microsoft' not in av]
                
                if len(third_party) > 1:
                    self.add_finding(
                        title="Flere antivirus installert",
                        status=Status.WARNING,
                        message=f"Funnet: {', '.join(third_party)}",
                        suggestion="Flere AV-programmer kan forårsake konflikter",
                        expected_benefit="Bedre systemytelse med kun ett AV",
                        priority=Priority.MEDIUM
                    )
                elif third_party:
                    self.add_finding(
                        title="Tredjeparts antivirus",
                        status=Status.INFO,
                        message=f"Installert: {third_party[0]}"
                    )
            except json.JSONDecodeError:
                pass




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 9: GPU & GRAFIKK
# ═══════════════════════════════════════════════════════════════════════════════

class GPUAnalyzer(BaseAnalyzer):
    """Analyserer grafikkort og skjerminnstillinger"""
    
    def analyze(self) -> List[Finding]:
        """Kjører GPU-analyse"""
        self._get_gpu_info()
        self._check_display_settings()
        
        if not self.quick_mode:
            self._check_visual_effects()
        
        return self.findings
    
    def _get_gpu_info(self):
        """9.1 Grafikkort-informasjon"""
        success, gpus = run_wmic(
            'path win32_VideoController get Name,AdapterRAM,DriverVersion,DriverDate'
        )
        
        if success and gpus:
            for gpu in gpus:
                name = gpu.get('Name', 'Ukjent GPU')
                vram = gpu.get('AdapterRAM', '0')
                driver_ver = gpu.get('DriverVersion', 'Ukjent')
                driver_date = gpu.get('DriverDate', '')
                
                try:
                    vram_bytes = int(vram)
                    vram_str = bytes_to_human(vram_bytes)
                except (ValueError, TypeError):
                    vram_str = 'Ukjent'
                
                # Parse driver-dato
                driver_date_str = 'Ukjent'
                if driver_date and len(driver_date) >= 8:
                    try:
                        year = driver_date[:4]
                        month = driver_date[4:6]
                        day = driver_date[6:8]
                        driver_date_str = f"{day}.{month}.{year}"
                        
                        # Sjekk om driver er gammel
                        driver_datetime = datetime(int(year), int(month), int(day))
                        age_days = (datetime.now() - driver_datetime).days
                        
                        if age_days > 365:
                            self.add_finding(
                                title="Gammel grafikkdriver",
                                status=Status.WARNING,
                                message=f"{name} - Driver fra {driver_date_str}",
                                suggestion="Sjekk produsentens nettside for oppdatert driver",
                                expected_benefit="Bedre ytelse og kompatibilitet",
                                priority=Priority.LOW
                            )
                    except (ValueError, TypeError):
                        pass
                
                self.add_finding(
                    title="Grafikkort",
                    status=Status.INFO,
                    message=f"{name} ({vram_str})",
                    details={
                        'name': name,
                        'vram': vram_str,
                        'driver': driver_ver,
                        'driver_date': driver_date_str
                    }
                )
    
    def _check_display_settings(self):
        """9.2 Skjerminnstillinger"""
        success, monitors = run_wmic(
            'path Win32_DesktopMonitor get Name,ScreenHeight,ScreenWidth'
        )
        
        # Hent faktisk oppløsning via systemmetrikker
        if os.name == 'nt':
            try:
                user32 = ctypes.windll.user32
                width = user32.GetSystemMetrics(0)
                height = user32.GetSystemMetrics(1)
                
                self.add_finding(
                    title="Skjermoppløsning",
                    status=Status.INFO,
                    message=f"{width} x {height} piksler"
                )
            except Exception:
                pass
        
        # Sjekk oppdateringsfrekvens via PowerShell
        ps_cmd = '''
        Add-Type -AssemblyName System.Windows.Forms
        $screen = [System.Windows.Forms.Screen]::PrimaryScreen
        $devMode = New-Object System.Management.Automation.PSObject
        # Forsøk å hente refresh rate via WMI
        $mode = Get-CimInstance -ClassName Win32_VideoController | Select-Object CurrentRefreshRate
        Write-Output "RefreshRate:$($mode.CurrentRefreshRate)"
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and 'RefreshRate:' in stdout:
            try:
                rate = int(stdout.split('RefreshRate:')[1].strip())
                if rate and rate <= 60:
                    self.add_finding(
                        title="Oppdateringsfrekvens",
                        status=Status.INFO,
                        message=f"Skjermen kjører på {rate} Hz",
                        suggestion="Hvis skjermen støtter høyere, juster i Skjerminnstillinger",
                        expected_benefit="Jevnere bilde ved gaming/arbeid",
                        priority=Priority.LOW
                    )
                elif rate:
                    self.add_finding(
                        title="Oppdateringsfrekvens",
                        status=Status.OK,
                        message=f"Skjermen kjører på {rate} Hz"
                    )
            except ValueError:
                pass
    
    def _check_visual_effects(self):
        """9.4 Visuelle effekter"""
        success, value = get_registry_value(
            winreg.HKEY_CURRENT_USER if WINREG_AVAILABLE else 0,
            r'Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects',
            'VisualFXSetting'
        )
        
        if success:
            if value == 0:  # Let Windows choose
                self.add_finding(
                    title="Visuelle effekter",
                    status=Status.INFO,
                    message="Windows velger automatisk visuelle effekter",
                    suggestion="For eldre PC: Velg 'Juster for best ytelse' i Systemegenskaper",
                    expected_benefit="Raskere respons på eldre maskinvare",
                    priority=Priority.LOW
                )
            elif value == 2:  # Best performance
                self.add_finding(
                    title="Visuelle effekter",
                    status=Status.OK,
                    message="Optimalisert for ytelse"
                )


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 10: DRIVER-ANALYSE
# ═══════════════════════════════════════════════════════════════════════════════

class DriverAnalyzer(BaseAnalyzer):
    """Analyserer drivere og enheter"""
    
    def analyze(self) -> List[Finding]:
        """Kjører driver-analyse"""
        self._check_problem_devices()
        
        if not self.quick_mode:
            self._analyze_driver_age()
        
        return self.findings
    
    def _check_problem_devices(self):
        """10.2 Problematiske enheter"""
        ps_cmd = '''
        Get-PnpDevice -Status Error, Degraded, Unknown -ErrorAction SilentlyContinue | 
        Select-Object Class, FriendlyName, Status | ConvertTo-Json
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and stdout.strip():
            try:
                devices = json.loads(stdout)
                if isinstance(devices, dict):
                    devices = [devices]
                
                problem_devices = [d for d in devices if d.get('FriendlyName')]
                
                if problem_devices:
                    self.add_finding(
                        title="Enheter med problemer",
                        status=Status.WARNING,
                        message=f"{len(problem_devices)} enhet(er) har driver-problemer",
                        suggestion="Åpne Enhetsbehandling for å oppdatere eller installere drivere",
                        expected_benefit="Full funksjonalitet for alle enheter",
                        priority=Priority.MEDIUM,
                        details={'devices': problem_devices[:10]}
                    )
                else:
                    self.add_finding(
                        title="Enhetsstatus",
                        status=Status.OK,
                        message="Alle enheter fungerer normalt"
                    )
            except json.JSONDecodeError:
                pass
    
    def _analyze_driver_age(self):
        """10.3 Driver-alder"""
        ps_cmd = '''
        Get-WmiObject Win32_PnPSignedDriver | 
        Where-Object { $_.DriverDate } |
        Select-Object DeviceName, DriverVersion, DriverDate |
        Sort-Object DriverDate |
        Select-Object -First 5 |
        ConvertTo-Json
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and stdout.strip():
            try:
                drivers = json.loads(stdout)
                if isinstance(drivers, dict):
                    drivers = [drivers]
                
                old_drivers = []
                two_years_ago = datetime.now() - timedelta(days=730)
                
                for driver in drivers:
                    date_str = driver.get('DriverDate', '')
                    name = driver.get('DeviceName', 'Ukjent')
                    
                    if date_str and len(date_str) >= 8:
                        try:
                            # WMI returnerer dato som "yyyymmdd..."
                            year = int(date_str[:4])
                            month = int(date_str[4:6])
                            day = int(date_str[6:8])
                            
                            driver_date = datetime(year, month, day)
                            if driver_date < two_years_ago:
                                old_drivers.append({
                                    'name': name,
                                    'date': f"{day:02d}.{month:02d}.{year}"
                                })
                        except (ValueError, TypeError):
                            continue
                
                if old_drivers:
                    self.add_finding(
                        title="Eldre drivere funnet",
                        status=Status.INFO,
                        message=f"{len(old_drivers)} driver(e) er over 2 år gamle",
                        suggestion="Vurder å oppdatere via Enhetsbehandling eller produsentens nettside",
                        expected_benefit="Potensielt bedre ytelse og sikkerhet",
                        priority=Priority.LOW,
                        details={'old_drivers': old_drivers}
                    )
            except json.JSONDecodeError:
                pass


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 11: PLANLAGTE OPPGAVER
# ═══════════════════════════════════════════════════════════════════════════════

class TaskAnalyzer(BaseAnalyzer):
    """Analyserer planlagte oppgaver"""
    
    def analyze(self) -> List[Finding]:
        """Kjører oppgaveanalyse"""
        if not self.quick_mode:
            self._analyze_scheduled_tasks()
        
        return self.findings
    
    def _analyze_scheduled_tasks(self):
        """11.1-11.3 Planlagte oppgaver"""
        success, stdout, _ = run_command('schtasks /query /FO CSV /NH')
        
        if not success:
            return
        
        tasks = []
        for line in stdout.split('\n'):
            if line.strip() and '\\' in line:
                parts = line.strip('"').split('","')
                if parts:
                    task_name = parts[0]
                    if not task_name.startswith('\\Microsoft\\Windows'):
                        tasks.append(task_name)
        
        # Tell tredjeparts oppgaver
        third_party = [t for t in tasks if not t.startswith('\\Microsoft')]
        
        if len(third_party) > 30:
            self.add_finding(
                title="Mange tredjeparts oppgaver",
                status=Status.INFO,
                message=f"{len(third_party)} planlagte oppgaver fra tredjepart",
                suggestion="Gjennomgå oppgavene i Oppgaveplanlegger",
                expected_benefit="Reduser unødvendig bakgrunnsaktivitet",
                priority=Priority.LOW,
                details={'tasks': third_party[:20]}
            )
        elif third_party:
            self.add_finding(
                title="Planlagte oppgaver",
                status=Status.OK,
                message=f"{len(third_party)} tredjeparts oppgaver - normalt antall"
            )


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 12: TJENESTER
# ═══════════════════════════════════════════════════════════════════════════════

class ServiceAnalyzer(BaseAnalyzer):
    """Analyserer Windows-tjenester"""
    
    # Tjenester som ofte kan settes til manuell
    OPTIONAL_SERVICES = [
        ('Spooler', 'Print Spooler', 'skriver'),
        ('Fax', 'Fax', 'faks'),
        ('bthserv', 'Bluetooth Support Service', 'Bluetooth'),
        ('WSearch', 'Windows Search', 'søk'),
        ('XblAuthManager', 'Xbox Live Auth Manager', 'Xbox'),
        ('XblGameSave', 'Xbox Live Game Save', 'Xbox'),
    ]
    
    def analyze(self) -> List[Finding]:
        """Kjører tjenesteanalyse"""
        self._check_optional_services()
        
        if not self.quick_mode:
            self._check_failed_services()
            self._check_third_party_services()
        
        return self.findings
    
    def _check_optional_services(self):
        """12.1 Potensielt unødvendige tjenester"""
        running_optional = []
        
        for service_name, display_name, feature in self.OPTIONAL_SERVICES:
            success, stdout, _ = run_command(f'sc query {service_name}')
            
            if success and 'RUNNING' in stdout.upper():
                running_optional.append(f"{display_name} ({feature})")
        
        if running_optional:
            self.add_finding(
                title="Valgfrie tjenester",
                status=Status.INFO,
                message=f"{len(running_optional)} tjenester kan evt. deaktiveres",
                suggestion="Via services.msc - kun hvis du ikke bruker funksjonen",
                expected_benefit="Marginalt lavere ressursbruk",
                priority=Priority.LOW,
                details={'services': running_optional}
            )
    
    def _check_failed_services(self):
        """12.3 Feilede tjenester"""
        ps_cmd = '''
        Get-Service | Where-Object { $_.StartType -eq 'Automatic' -and $_.Status -ne 'Running' } |
        Select-Object Name, DisplayName, Status | ConvertTo-Json
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and stdout.strip():
            try:
                services = json.loads(stdout)
                if isinstance(services, dict):
                    services = [services]
                
                failed = [s for s in services if s.get('DisplayName')]
                
                if len(failed) > 5:
                    self.add_finding(
                        title="Tjenester som ikke kjører",
                        status=Status.WARNING,
                        message=f"{len(failed)} auto-start tjenester kjører ikke",
                        suggestion="Sjekk services.msc for feil",
                        expected_benefit="Full funksjonalitet",
                        priority=Priority.LOW,
                        details={'services': failed[:10]}
                    )
            except json.JSONDecodeError:
                pass
    
    def _check_third_party_services(self):
        """12.2 Tredjeparts tjenester"""
        ps_cmd = '''
        Get-WmiObject Win32_Service | 
        Where-Object { $_.PathName -notlike '*Windows*' -and $_.PathName -notlike '*Microsoft*' -and $_.State -eq 'Running' } |
        Select-Object Name, DisplayName, PathName |
        ConvertTo-Json
        '''
        
        success, stdout, _ = run_powershell(ps_cmd, timeout=60)
        
        if success and stdout.strip():
            try:
                services = json.loads(stdout)
                if isinstance(services, dict):
                    services = [services]
                
                third_party = [s for s in services if s.get('DisplayName')]
                
                if third_party:
                    self.add_finding(
                        title="Tredjeparts tjenester",
                        status=Status.INFO,
                        message=f"{len(third_party)} tredjeparts tjenester kjører",
                        details={'count': len(third_party)}
                    )
            except json.JSONDecodeError:
                pass




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 13: BATTERI & STRØM
# ═══════════════════════════════════════════════════════════════════════════════

class PowerAnalyzer(BaseAnalyzer):
    """Analyserer batteri og strøminnstillinger (for bærbare)"""
    
    def analyze(self) -> List[Finding]:
        """Kjører strømanalyse"""
        self._check_battery()
        self._check_power_settings()
        
        return self.findings
    
    def _check_battery(self):
        """13.1 Batterihelse"""
        # Sjekk om dette er en bærbar med batteri
        success, batteries = run_wmic(
            'path Win32_Battery get EstimatedChargeRemaining,BatteryStatus,DesignCapacity'
        )
        
        if not success or not batteries:
            return  # Ingen batteri - stasjonær PC
        
        for battery in batteries:
            charge = battery.get('EstimatedChargeRemaining', '')
            status = battery.get('BatteryStatus', '')
            
            if charge:
                self.add_finding(
                    title="Batteristatus",
                    status=Status.INFO,
                    message=f"Batterinivå: {charge}%"
                )
        
        # Gi hint om batterirapport
        self.add_finding(
            title="Detaljert batterirapport",
            status=Status.INFO,
            message="For full batterihelserapport:",
            suggestion="Kjør 'powercfg /batteryreport' som administrator",
            expected_benefit="Detaljert oversikt over batteriets tilstand"
        )
    
    def _check_power_settings(self):
        """13.2 Strøminnstillinger"""
        # Sjekk skjerm-timeout
        ps_cmd = '''
        try {
            $plan = powercfg /query SCHEME_CURRENT SUB_VIDEO VIDEOIDLE
            $plan
        } catch {}
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and stdout:
            # Parse timeout-verdier
            ac_match = re.search(r'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)', stdout)
            dc_match = re.search(r'Current DC Power Setting Index:\s*0x([0-9a-fA-F]+)', stdout)
            
            if ac_match:
                try:
                    seconds = int(ac_match.group(1), 16)
                    minutes = seconds // 60
                    if minutes == 0:
                        self.add_finding(
                            title="Skjerm slås aldri av",
                            status=Status.INFO,
                            message="Skjermen er satt til å aldri slå seg av (på strøm)",
                            suggestion="For strømsparing: Sett skjerm-timeout i Strøminnstillinger",
                            priority=Priority.LOW
                        )
                except ValueError:
                    pass


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 14: DISK I/O & YTELSE
# ═══════════════════════════════════════════════════════════════════════════════

class DiskIOAnalyzer(BaseAnalyzer):
    """Analyserer disk I/O-ytelse"""
    
    def analyze(self) -> List[Finding]:
        """Kjører disk I/O-analyse"""
        self._check_disk_queue()
        self._check_trim_status()
        
        if not self.quick_mode:
            self._check_top_disk_users()
        
        return self.findings
    
    def _check_disk_queue(self):
        """14.1 Disk-kø"""
        ps_cmd = r'''
        $disk = Get-Counter '\PhysicalDisk(_Total)\Current Disk Queue Length' -ErrorAction SilentlyContinue
        if ($disk) { $disk.CounterSamples[0].CookedValue }
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and stdout.strip():
            try:
                queue_length = float(stdout.strip())
                
                if queue_length > 5:
                    self.add_finding(
                        title="Høy disk-kø",
                        status=Status.WARNING,
                        message=f"Disk-kølengde: {queue_length:.1f}",
                        suggestion="Disken er overbelastet - sjekk prosesser med høy disk-bruk",
                        expected_benefit="Identifiser flaskehalser",
                        priority=Priority.MEDIUM
                    )
                else:
                    self.add_finding(
                        title="Disk-kø",
                        status=Status.OK,
                        message=f"Disk-kølengde: {queue_length:.1f} - normal"
                    )
            except ValueError:
                pass
    
    def _check_trim_status(self):
        """14.3 TRIM-status for SSD"""
        success, stdout, _ = run_command('fsutil behavior query DisableDeleteNotify')
        
        if success and stdout:
            if 'DisableDeleteNotify = 0' in stdout or 'DisableDeleteNotify = 0' in stdout.replace(' ', ''):
                self.add_finding(
                    title="TRIM (SSD)",
                    status=Status.OK,
                    message="TRIM er aktivert - bra for SSD-helse"
                )
            elif 'DisableDeleteNotify = 1' in stdout:
                self.add_finding(
                    title="TRIM deaktivert",
                    status=Status.WARNING,
                    message="TRIM er deaktivert",
                    suggestion="Aktiver med 'fsutil behavior set DisableDeleteNotify 0'",
                    expected_benefit="Bedre SSD-ytelse og levetid",
                    priority=Priority.MEDIUM
                )
    
    def _check_top_disk_users(self):
        """14.2 Prosesser med høy disk I/O"""
        # Dette krever Resource Monitor-data som er vanskelig å hente
        # Vi gir et generelt hint
        self.add_finding(
            title="Disk I/O-overvåking",
            status=Status.INFO,
            message="For detaljert disk-bruk per prosess:",
            suggestion="Åpne Ressursovervåking > Disk-fanen"
        )


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 15: VIRTUALISERING
# ═══════════════════════════════════════════════════════════════════════════════

class VirtualizationChecker(BaseAnalyzer):
    """Sjekker virtualiseringsfunksjoner"""
    
    def analyze(self) -> List[Finding]:
        """Kjører virtualiseringssjekk"""
        self._check_hyperv()
        self._check_wsl()
        
        if not self.quick_mode:
            self._check_vbs()
        
        return self.findings
    
    def _check_hyperv(self):
        """15.1 Hyper-V status"""
        success, stdout, _ = run_command('dism /online /get-features /format:table')
        
        if success and stdout:
            if 'Microsoft-Hyper-V' in stdout and 'Enabled' in stdout:
                # Sjekk om det er noen VMs
                ps_cmd = 'Get-VM -ErrorAction SilentlyContinue | Measure-Object | Select-Object -ExpandProperty Count'
                success2, stdout2, _ = run_powershell(ps_cmd)
                
                vm_count = 0
                if success2 and stdout2.strip():
                    try:
                        vm_count = int(stdout2.strip())
                    except ValueError:
                        pass
                
                if vm_count == 0:
                    self.add_finding(
                        title="Hyper-V aktivert uten VMs",
                        status=Status.INFO,
                        message="Hyper-V er på, men ingen virtuelle maskiner",
                        suggestion="Kan deaktiveres for marginalt bedre gaming-ytelse",
                        expected_benefit="Litt bedre ytelse i noen spill",
                        priority=Priority.LOW
                    )
                else:
                    self.add_finding(
                        title="Hyper-V",
                        status=Status.INFO,
                        message=f"Hyper-V er aktivert med {vm_count} VM(s)"
                    )
    
    def _check_wsl(self):
        """15.2 WSL status"""
        success, stdout, _ = run_command('wsl --status')
        
        if success and 'Default Distribution' in stdout:
            self.add_finding(
                title="WSL installert",
                status=Status.INFO,
                message="Windows Subsystem for Linux er aktivt",
                suggestion="Deaktiver via Windows-funksjoner hvis ubrukt",
                expected_benefit="Frigjør noe minne hvis ikke i bruk",
                priority=Priority.LOW
            )
        elif 'not' in stdout.lower() or not success:
            pass  # WSL ikke installert
    
    def _check_vbs(self):
        """15.3 Virtualization-Based Security"""
        ps_cmd = r'''
        try {
            $dg = Get-CimInstance -ClassName Win32_DeviceGuard -Namespace root\Microsoft\Windows\DeviceGuard -ErrorAction SilentlyContinue
            if ($dg) {
                Write-Output "VBS:$($dg.VirtualizationBasedSecurityStatus)"
                Write-Output "HVCI:$($dg.CodeIntegrityPolicyEnforcementStatus)"
            }
        } catch {}
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and 'VBS:' in stdout:
            if 'VBS:2' in stdout:  # Running
                self.add_finding(
                    title="Memory Integrity",
                    status=Status.OK,
                    message="Virtualization-Based Security er aktivt"
                )
            elif 'VBS:0' in stdout or 'VBS:1' in stdout:
                self.add_finding(
                    title="Memory Integrity deaktivert",
                    status=Status.INFO,
                    message="Kjerneisolasjon / Memory Integrity er av",
                    suggestion="Kan aktiveres via Windows-sikkerhet for økt beskyttelse",
                    expected_benefit="Bedre beskyttelse mot kernel-angrep",
                    priority=Priority.LOW
                )


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 16: MILJØVARIABLER & SYSTEM
# ═══════════════════════════════════════════════════════════════════════════════

class EnvironmentAnalyzer(BaseAnalyzer):
    """Analyserer miljøvariabler og systeminfo"""
    
    def analyze(self) -> List[Finding]:
        """Kjører miljøanalyse"""
        self._analyze_path()
        self._get_system_info()
        self._check_uptime()
        
        return self.findings
    
    def _analyze_path(self):
        """16.1 PATH-analyse"""
        path_var = os.environ.get('PATH', '')
        paths = path_var.split(os.pathsep)
        
        # Sjekk for duplikater
        seen = set()
        duplicates = []
        invalid = []
        
        for p in paths:
            p_lower = p.lower().strip()
            if p_lower in seen:
                duplicates.append(p)
            else:
                seen.add(p_lower)
            
            # Sjekk om stien eksisterer
            if p.strip() and not os.path.exists(p.strip()):
                invalid.append(p)
        
        if duplicates:
            self.add_finding(
                title="Duplikater i PATH",
                status=Status.INFO,
                message=f"{len(duplicates)} duplikate stier i PATH",
                suggestion="Rydd opp via Systemegenskaper > Miljøvariabler",
                priority=Priority.LOW
            )
        
        if len(invalid) > 5:
            self.add_finding(
                title="Ugyldige PATH-stier",
                status=Status.INFO,
                message=f"{len(invalid)} stier i PATH eksisterer ikke",
                suggestion="Fjern ugyldige stier via Miljøvariabler",
                expected_benefit="Renere konfigurasjon",
                priority=Priority.LOW
            )
    
    def _get_system_info(self):
        """16.3 Systeminfo"""
        # Windows-versjon
        try:
            win_ver = platform.version()
            win_release = platform.release()
            
            self.add_finding(
                title="Windows-versjon",
                status=Status.INFO,
                message=f"Windows {win_release} (Build {win_ver})"
            )
        except Exception:
            pass
        
        # Maskinnavn
        hostname = socket.gethostname()
        self.add_finding(
            title="PC-navn",
            status=Status.INFO,
            message=hostname
        )
    
    def _check_uptime(self):
        """Sjekk oppetid"""
        ps_cmd = '''
        $os = Get-CimInstance Win32_OperatingSystem
        $uptime = (Get-Date) - $os.LastBootUpTime
        Write-Output "Days:$($uptime.Days)|Hours:$($uptime.Hours)"
        '''
        
        success, stdout, _ = run_powershell(ps_cmd)
        
        if success and 'Days:' in stdout:
            try:
                parts = stdout.strip().split('|')
                days = int(parts[0].split(':')[1])
                hours = int(parts[1].split(':')[1])
                
                if days > 30:
                    self.add_finding(
                        title="Lang oppetid",
                        status=Status.WARNING,
                        message=f"Systemet har kjørt i {days} dager uten omstart",
                        suggestion="En omstart kan løse akkumulerte problemer",
                        expected_benefit="Frigjør minne og fikser midlertidige feil",
                        priority=Priority.LOW
                    )
                elif days > 7:
                    self.add_finding(
                        title="Oppetid",
                        status=Status.INFO,
                        message=f"Oppetid: {days} dager, {hours} timer",
                        suggestion="Vurder en omstart for å oppfriske systemet",
                        priority=Priority.LOW
                    )
                else:
                    self.add_finding(
                        title="Oppetid",
                        status=Status.OK,
                        message=f"Oppetid: {days} dager, {hours} timer"
                    )
            except (ValueError, IndexError):
                pass




# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 17: BROWSER & APPS
# ═══════════════════════════════════════════════════════════════════════════════

class BrowserAnalyzer(BaseAnalyzer):
    """Analyserer nettlesere og cache"""
    
    # Kjente browser cache-stier
    BROWSER_CACHE_PATHS = {
        'Chrome': [
            '{LOCALAPPDATA}\\Google\\Chrome\\User Data\\Default\\Cache',
            '{LOCALAPPDATA}\\Google\\Chrome\\User Data\\Default\\Code Cache',
        ],
        'Edge': [
            '{LOCALAPPDATA}\\Microsoft\\Edge\\User Data\\Default\\Cache',
            '{LOCALAPPDATA}\\Microsoft\\Edge\\User Data\\Default\\Code Cache',
        ],
        'Firefox': [
            '{LOCALAPPDATA}\\Mozilla\\Firefox\\Profiles',
        ],
        'Brave': [
            '{LOCALAPPDATA}\\BraveSoftware\\Brave-Browser\\User Data\\Default\\Cache',
        ],
    }
    
    def analyze(self) -> List[Finding]:
        """Kjører browser-analyse"""
        self._detect_browsers()
        
        if not self.quick_mode:
            self._analyze_browser_cache()
        
        return self.findings
    
    def _detect_browsers(self):
        """17.1 Installerte nettlesere"""
        browsers_found = []
        
        # Sjekk vanlige browser-stier
        browser_paths = {
            'Google Chrome': r'C:\Program Files\Google\Chrome\Application\chrome.exe',
            'Microsoft Edge': r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
            'Mozilla Firefox': r'C:\Program Files\Mozilla Firefox\firefox.exe',
            'Brave': r'C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe',
            'Opera': r'C:\Users\{USER}\AppData\Local\Programs\Opera\opera.exe',
        }
        
        user = os.environ.get('USERNAME', '')
        
        for browser_name, path in browser_paths.items():
            check_path = path.replace('{USER}', user)
            if os.path.exists(check_path):
                browsers_found.append(browser_name)
            else:
                # Sjekk Program Files (x86) også
                alt_path = check_path.replace('Program Files', 'Program Files (x86)')
                if os.path.exists(alt_path):
                    browsers_found.append(browser_name)
        
        if browsers_found:
            self.add_finding(
                title="Installerte nettlesere",
                status=Status.INFO,
                message=', '.join(browsers_found)
            )
        
        # Finn standard-browser
        success, value = get_registry_value(
            winreg.HKEY_CURRENT_USER if WINREG_AVAILABLE else 0,
            r'SOFTWARE\Microsoft\Windows\Shell\Associations\URLAssociations\http\UserChoice',
            'ProgId'
        )
        
        if success and value:
            default_browser = 'Ukjent'
            if 'Chrome' in str(value):
                default_browser = 'Google Chrome'
            elif 'Edge' in str(value) or 'MSEdge' in str(value):
                default_browser = 'Microsoft Edge'
            elif 'Firefox' in str(value):
                default_browser = 'Mozilla Firefox'
            elif 'Brave' in str(value):
                default_browser = 'Brave'
            elif 'Opera' in str(value):
                default_browser = 'Opera'
            
            self.add_finding(
                title="Standard-nettleser",
                status=Status.INFO,
                message=default_browser
            )
    
    def _analyze_browser_cache(self):
        """17.2 Browser-cache størrelse"""
        localappdata = os.environ.get('LOCALAPPDATA', '')
        
        total_cache = 0
        browser_cache = {}
        
        for browser, paths in self.BROWSER_CACHE_PATHS.items():
            browser_total = 0
            for path_template in paths:
                path = path_template.replace('{LOCALAPPDATA}', localappdata)
                if os.path.exists(path):
                    if 'Firefox' in browser:
                        # Firefox har profil-mapper
                        try:
                            for profile in os.listdir(path):
                                cache_path = os.path.join(path, profile, 'cache2')
                                if os.path.exists(cache_path):
                                    browser_total += self._get_dir_size(cache_path)
                        except (PermissionError, OSError):
                            pass
                    else:
                        browser_total += self._get_dir_size(path)
            
            if browser_total > 0:
                browser_cache[browser] = browser_total
                total_cache += browser_total
        
        if total_cache > 1 * 1024**3:  # > 1 GB
            details = [f"{b}: {bytes_to_human(s)}" for b, s in browser_cache.items()]
            self.add_finding(
                title="Stor browser-cache",
                status=Status.INFO,
                message=f"Browser-cache bruker {bytes_to_human(total_cache)}",
                suggestion="Tøm cache via nettleserens innstillinger",
                expected_benefit=f"Frigjør opptil {bytes_to_human(total_cache)}",
                priority=Priority.LOW,
                details={'browsers': details}
            )
        elif total_cache > 0:
            self.add_finding(
                title="Browser-cache",
                status=Status.OK,
                message=f"Browser-cache: {bytes_to_human(total_cache)}"
            )
    
    def _get_dir_size(self, path: str, max_depth: int = 3) -> int:
        """Beregner mappestørrelse (begrenset dybde)"""
        total = 0
        try:
            for entry in os.scandir(path):
                try:
                    if entry.is_file(follow_symlinks=False):
                        total += entry.stat().st_size
                    elif entry.is_dir(follow_symlinks=False) and max_depth > 0:
                        total += self._get_dir_size(entry.path, max_depth - 1)
                except (PermissionError, OSError):
                    continue
        except (PermissionError, OSError):
            pass
        return total


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 18: AUDIO
# ═══════════════════════════════════════════════════════════════════════════════

class AudioAnalyzer(BaseAnalyzer):
    """Analyserer lydenheter og -innstillinger"""
    
    def analyze(self) -> List[Finding]:
        """Kjører lydanalyse"""
        self._check_audio_devices()
        self._check_audio_service()
        
        return self.findings
    
    def _check_audio_devices(self):
        """18.1 Lydenheter"""
        success, devices = run_wmic(
            'sounddev get Name,Status'
        )
        
        if success and devices:
            active_devices = [d.get('Name', '') for d in devices if d.get('Name')]
            
            if active_devices:
                self.add_finding(
                    title="Lydenheter",
                    status=Status.INFO,
                    message=f"{len(active_devices)} lydenhet(er) funnet",
                    details={'devices': active_devices}
                )
    
    def _check_audio_service(self):
        """18.2 Audio-tjeneste"""
        success, stdout, _ = run_command('sc query AudioSrv')
        
        if success:
            if 'RUNNING' in stdout.upper():
                self.add_finding(
                    title="Windows Audio",
                    status=Status.OK,
                    message="Lydtjenesten kjører normalt"
                )
            else:
                self.add_finding(
                    title="Windows Audio",
                    status=Status.WARNING,
                    message="Lydtjenesten kjører ikke",
                    suggestion="Start tjenesten via services.msc",
                    priority=Priority.MEDIUM
                )


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 19: INDEKSERING & SØK
# ═══════════════════════════════════════════════════════════════════════════════

class IndexAnalyzer(BaseAnalyzer):
    """Analyserer Windows Search indeksering"""
    
    def analyze(self) -> List[Finding]:
        """Kjører indeksanalyse"""
        self._check_search_service()
        self._check_index_size()
        
        return self.findings
    
    def _check_search_service(self):
        """19.1 Windows Search status"""
        success, stdout, _ = run_command('sc query WSearch')
        
        if success:
            if 'RUNNING' in stdout.upper():
                self.add_finding(
                    title="Windows Search",
                    status=Status.INFO,
                    message="Søketjenesten er aktiv",
                    suggestion="Kan deaktiveres på SSD for marginalt lavere ressursbruk",
                    priority=Priority.LOW
                )
            else:
                self.add_finding(
                    title="Windows Search",
                    status=Status.INFO,
                    message="Søketjenesten er inaktiv"
                )
    
    def _check_index_size(self):
        """19.1 Indeksstørrelse"""
        index_path = os.path.join(
            os.environ.get('PROGRAMDATA', r'C:\ProgramData'),
            'Microsoft', 'Search', 'Data', 'Applications', 'Windows'
        )
        
        if os.path.exists(index_path):
            try:
                total_size = 0
                for entry in os.scandir(index_path):
                    if entry.is_file():
                        total_size += entry.stat().st_size
                
                if total_size > 1 * 1024**3:  # > 1 GB
                    self.add_finding(
                        title="Stor søkeindeks",
                        status=Status.INFO,
                        message=f"Søkeindeksen bruker {bytes_to_human(total_size)}",
                        suggestion="Begrens indekserte plasseringer i Indekseringsalternativer",
                        expected_benefit="Frigjør diskplass",
                        priority=Priority.LOW
                    )
            except (PermissionError, OSError):
                pass


# ═══════════════════════════════════════════════════════════════════════════════
#                       KATEGORI 20: MINIDUMP & KRASJANALYSE
# ═══════════════════════════════════════════════════════════════════════════════

class CrashAnalyzer(BaseAnalyzer):
    """Analyserer systemkrasj og feil"""
    
    def analyze(self) -> List[Finding]:
        """Kjører krasjanalyse"""
        self._check_bsod_history()
        
        if not self.quick_mode:
            self._check_application_crashes()
        
        return self.findings
    
    def _check_bsod_history(self):
        """20.1 BSOD-historikk"""
        minidump_path = os.path.join(
            os.environ.get('SYSTEMROOT', r'C:\Windows'),
            'Minidump'
        )
        
        if os.path.exists(minidump_path):
            try:
                dumps = list(os.scandir(minidump_path))
                dump_files = [d for d in dumps if d.is_file() and d.name.endswith('.dmp')]
                
                # Tell dumps fra siste 30 dager
                thirty_days_ago = datetime.now().timestamp() - (30 * 24 * 60 * 60)
                recent_dumps = [
                    d for d in dump_files 
                    if d.stat().st_mtime > thirty_days_ago
                ]
                
                if len(recent_dumps) > 3:
                    self.add_finding(
                        title="Flere blåskjermer",
                        status=Status.WARNING,
                        message=f"{len(recent_dumps)} blåskjermer siste 30 dager",
                        suggestion="Undersøk med Event Viewer eller WhoCrashed",
                        expected_benefit="Identifiser og fiks ustabilitetsårsak",
                        priority=Priority.HIGH
                    )
                elif recent_dumps:
                    self.add_finding(
                        title="Blåskjerm-historikk",
                        status=Status.INFO,
                        message=f"{len(recent_dumps)} blåskjerm(er) siste 30 dager"
                    )
                else:
                    self.add_finding(
                        title="Blåskjerm-historikk",
                        status=Status.OK,
                        message="Ingen blåskjermer siste 30 dager"
                    )
            except (PermissionError, OSError):
                self.add_finding(
                    title="Blåskjerm-historikk",
                    status=Status.INFO,
                    message="Krever administrator for å sjekke minidumps"
                )
        else:
            self.add_finding(
                title="Blåskjerm-historikk",
                status=Status.OK,
                message="Ingen minidump-mappe funnet - sannsynligvis ingen krasj"
            )
    
    def _check_application_crashes(self):
        """20.2 Applikasjonskrasj"""
        ps_cmd = '''
        Get-WinEvent -FilterHashtable @{LogName='Application';ID=1000;StartTime=(Get-Date).AddDays(-7)} -MaxEvents 20 -ErrorAction SilentlyContinue |
        Group-Object { $_.Properties[0].Value } |
        Sort-Object Count -Descending |
        Select-Object -First 5 Name, Count |
        ConvertTo-Json
        '''
        
        success, stdout, _ = run_powershell(ps_cmd, timeout=30)
        
        if success and stdout.strip():
            try:
                crashes = json.loads(stdout)
                if isinstance(crashes, dict):
                    crashes = [crashes]
                
                significant = [c for c in crashes if c.get('Count', 0) > 3]
                
                if significant:
                    top_crasher = significant[0]
                    self.add_finding(
                        title="Hyppige programkrasj",
                        status=Status.WARNING,
                        message=f"{top_crasher.get('Name', 'Ukjent')} har krasjet {top_crasher.get('Count', 0)} ganger siste uke",
                        suggestion="Oppdater eller reinstaller programmet",
                        expected_benefit="Mer stabil brukeropplevelse",
                        priority=Priority.MEDIUM
                    )
            except json.JSONDecodeError:
                pass




# ═══════════════════════════════════════════════════════════════════════════════
#                              HOVEDKLASSE
# ═══════════════════════════════════════════════════════════════════════════════

class DeepSystemAudit:
    """
    Hovedklasse for DeepSystemAudit - Omfattende Windows Systemanalyse
    
    100% READ-ONLY - Endrer INGENTING på systemet
    Gir kun FORSLAG som brukeren selv må utføre
    """
    
    VERSION = "1.0.0"
    
    def __init__(
        self, 
        quick_mode: bool = False, 
        color_enabled: bool = True,
        output_format: str = 'terminal'
    ):
        self.quick_mode = quick_mode
        self.output_format = output_format
        self.color = ColorOutput(enabled=color_enabled)
        self.score_calc = ScoreCalculator()
        self.rec_engine = RecommendationEngine()
        
        self.findings: List[Finding] = []
        self.category_scores: Dict[str, int] = {}
        self.start_time = None
        self.end_time = None
        
        # Alle analysemoduler
        self.analyzers = [
            StorageAnalyzer,
            MemoryAnalyzer,
            NetworkAnalyzer,
            BootAnalyzer,
            BloatwareScanner,
            CPUAnalyzer,
            IntegrityChecker,
            SecurityAuditor,
            GPUAnalyzer,
            DriverAnalyzer,
            TaskAnalyzer,
            ServiceAnalyzer,
            PowerAnalyzer,
            DiskIOAnalyzer,
            VirtualizationChecker,
            EnvironmentAnalyzer,
            BrowserAnalyzer,
            AudioAnalyzer,
            IndexAnalyzer,
            CrashAnalyzer,
        ]
    
    def run(self) -> Dict[str, Any]:
        """Kjører fullstendig systemanalyse"""
        self.start_time = datetime.now()
        
        if self.output_format == 'terminal':
            self._print_header()
        
        total_analyzers = len(self.analyzers)
        
        for i, analyzer_class in enumerate(self.analyzers, 1):
            analyzer_name = analyzer_class.__name__.replace('Analyzer', '').replace('Checker', '').replace('Scanner', '')
            
            if self.output_format == 'terminal':
                self._print_progress(i, total_analyzers, analyzer_name)
            
            try:
                analyzer = analyzer_class(self.color, self.quick_mode)
                findings = analyzer.analyze()
                self.findings.extend(findings)
                
                # Beregn score for denne kategorien
                category = analyzer_name.lower()
                self.category_scores[category] = self.score_calc.calculate_category_score(findings)
            except Exception as e:
                # Aldri la scriptet krasje - fortsett med neste
                self.findings.append(Finding(
                    category=analyzer_name.lower(),
                    title=f"Feil under {analyzer_name}",
                    status=Status.UNKNOWN,
                    message=f"Kunne ikke fullføre analyse: {str(e)[:50]}"
                ))
        
        self.end_time = datetime.now()
        
        # Beregn total score
        total_score = self.score_calc.calculate_total_score(self.category_scores)
        
        # Generer rapport
        result = self._generate_report(total_score)
        
        if self.output_format == 'terminal':
            self._print_report(result)
        elif self.output_format == 'json':
            print(json.dumps(result, indent=2, default=str, ensure_ascii=False))
        elif self.output_format == 'html':
            print(self._generate_html_report(result))
        
        return result
    
    def _print_header(self):
        """Skriver ut header"""
        print()
        print(self.color.header("═" * 70))
        print(self.color.header("         🖥️  DeepSystemAudit - Windows Systemanalyse"))
        print(self.color.header("═" * 70))
        print()
        print(self.color.dim(f"  Versjon: {self.VERSION}"))
        print(self.color.dim(f"  Modus: {'Hurtigskann' if self.quick_mode else 'Full analyse'}"))
        print(self.color.dim(f"  Admin: {'Ja' if is_admin() else 'Nei (noen sjekker begrenset)'}"))
        print()
        print(self.color.info("Scriptet er 100% READ-ONLY - ingen endringer gjøres"))
        print()
        print(self.color.header("─" * 70))
        print()
    
    def _print_progress(self, current: int, total: int, name: str):
        """Viser fremdrift"""
        pct = int((current / total) * 100)
        bar_width = 30
        filled = int(bar_width * current / total)
        bar = '█' * filled + '░' * (bar_width - filled)
        
        # Bruk \r for å overskrive linjen
        status = f"  [{bar}] {pct:3d}% - Analyserer: {name:<25}"
        print(f"\r{status}", end='', flush=True)
        
        if current == total:
            print()  # Ny linje når ferdig
    
    def _generate_report(self, total_score: int) -> Dict[str, Any]:
        """Genererer rapport-data"""
        # Kategoriser funn
        critical_findings = [f for f in self.findings if f.status == Status.CRITICAL]
        warning_findings = [f for f in self.findings if f.status == Status.WARNING]
        ok_findings = [f for f in self.findings if f.status == Status.OK]
        info_findings = [f for f in self.findings if f.status == Status.INFO]
        
        # Generer handlingsliste
        actionable = [f for f in self.findings if f.suggestion]
        actions = self.rec_engine.generate_action_list(actionable)
        
        # Systeminfo
        hostname = socket.gethostname()
        try:
            win_ver = f"Windows {platform.release()} ({platform.version()})"
        except Exception:
            win_ver = "Windows"
        
        duration = (self.end_time - self.start_time).total_seconds()
        
        return {
            'meta': {
                'date': datetime.now().isoformat(),
                'hostname': hostname,
                'windows_version': win_ver,
                'duration_seconds': duration,
                'admin_mode': is_admin(),
                'quick_mode': self.quick_mode,
            },
            'scores': {
                'total': total_score,
                'categories': self.category_scores,
            },
            'summary': {
                'critical_count': len(critical_findings),
                'warning_count': len(warning_findings),
                'ok_count': len(ok_findings),
                'info_count': len(info_findings),
            },
            'critical_findings': [self._finding_to_dict(f) for f in critical_findings],
            'warning_findings': [self._finding_to_dict(f) for f in warning_findings],
            'ok_findings': [self._finding_to_dict(f) for f in ok_findings],
            'info_findings': [self._finding_to_dict(f) for f in info_findings],
            'action_list': actions,
        }
    
    def _finding_to_dict(self, finding: Finding) -> Dict[str, Any]:
        """Konverterer Finding til dictionary"""
        return {
            'category': finding.category,
            'title': finding.title,
            'status': finding.status.value,
            'message': finding.message,
            'suggestion': finding.suggestion,
            'expected_benefit': finding.expected_benefit,
            'priority': finding.priority.value if finding.priority else None,
            'details': finding.details,
        }
    
    def _print_report(self, result: Dict[str, Any]):
        """Skriver ut rapport til terminal"""
        print()
        print(self.color.header("═" * 70))
        print(self.color.header("                    🖥️ SYSTEMHELSE-RAPPORT"))
        print(self.color.header("═" * 70))
        print()
        
        # Meta-info
        meta = result['meta']
        print(f"  Dato: {meta['date'][:10]}          PC-navn: {meta['hostname']}")
        print(f"  Windows: {meta['windows_version'][:30]}")
        print(f"  Analysetid: {meta['duration_seconds']:.1f} sekunder")
        print()
        
        # Total score
        scores = result['scores']
        total = scores['total']
        print(self.color.header("─" * 70))
        print()
        print(f"            TOTAL YTELSESSCORE: {self.color.score_color(total)}/100 🌟")
        print()
        print(f"            {self.color.progress_bar(total, 40)}")
        print()
        
        # Kategori-scores
        print(self.color.header("─" * 70))
        print(self.color.subheader("  Kategoriscorer:"))
        print()
        
        categories = scores.get('categories', {})
        important_cats = ['storage', 'memory', 'security', 'network', 'cpu', 'integrity']
        
        for cat in important_cats:
            if cat in categories:
                score = categories[cat]
                cat_name = {
                    'storage': 'Lagring',
                    'memory': 'Minne',
                    'security': 'Sikkerhet',
                    'network': 'Nettverk',
                    'cpu': 'Prosessor',
                    'integrity': 'Integritet',
                }.get(cat, cat.title())
                print(f"    {cat_name:15} {self.color.progress_bar(score, 20)}")
        print()
        
        # Kritiske funn
        if result['critical_findings']:
            print(self.color.header("─" * 70))
            print(self.color.critical("KRITISKE FUNN (Høyeste prioritet)"))
            print()
            for finding in result['critical_findings']:
                print(self.color.critical(f"[KRITISK] {finding['title']}"))
                print(f"    → {finding['message']}")
                if finding['suggestion']:
                    print(f"    💡 Forslag: {finding['suggestion']}")
                if finding['expected_benefit']:
                    print(f"    ✨ Gevinst: {finding['expected_benefit']}")
                print()
        
        # Advarsler/Tips
        if result['warning_findings']:
            print(self.color.header("─" * 70))
            print(self.color.warning("ANBEFALTE FORBEDRINGER (Tips)"))
            print()
            for i, finding in enumerate(result['warning_findings'][:10], 1):
                print(self.color.warning(f"[TIPS #{i}] {finding['title']}"))
                print(f"    → {finding['message']}")
                if finding['suggestion']:
                    print(f"    💡 Forslag: {finding['suggestion']}")
                if finding['expected_benefit']:
                    print(f"    ✨ Gevinst: {finding['expected_benefit']}")
                print()
            
            if len(result['warning_findings']) > 10:
                print(self.color.dim(f"    ... og {len(result['warning_findings']) - 10} flere tips"))
                print()
        
        # OK-status
        if result['ok_findings']:
            print(self.color.header("─" * 70))
            print(self.color.ok("SYSTEMSTATUS (Alt OK)"))
            print()
            for finding in result['ok_findings'][:15]:
                print(self.color.ok(f"{finding['title']}: {finding['message']}"))
            
            if len(result['ok_findings']) > 15:
                print(self.color.dim(f"    ... og {len(result['ok_findings']) - 15} flere OK"))
            print()
        
        # Handlingsliste
        if result['action_list']:
            print(self.color.header("─" * 70))
            print(self.color.header("  HANDLINGSLISTE (Sortert etter prioritet)"))
            print(self.color.header("─" * 70))
            print()
            print(f"  {'#':3} {'Prioritet':12} Handling")
            print(f"  {'-'*3} {'-'*12} {'-'*45}")
            
            for action in result['action_list'][:15]:
                pri = action['priority']
                pri_icon = '⚠️' if pri == 'KRITISK' else '💡'
                print(f"  {action['number']:3} {pri_icon} {pri:10} {action['action'][:45]}")
            print()
        
        # Footer
        print(self.color.header("═" * 70))
        print()
        print(self.color.dim("  ℹ️  Dette scriptet LESER kun - ingen endringer ble gjort"))
        print(self.color.dim("  ℹ️  Alle forslag er valgfrie og må utføres manuelt"))
        print()
    
    def _generate_html_report(self, result: Dict[str, Any]) -> str:
        """Genererer HTML-rapport"""
        meta = result['meta']
        scores = result['scores']
        
        html = f'''<!DOCTYPE html>
<html lang="no">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>DeepSystemAudit Rapport - {meta['hostname']}</title>
    <style>
        body {{ font-family: 'Segoe UI', Tahoma, sans-serif; max-width: 900px; margin: 0 auto; padding: 20px; background: #1a1a2e; color: #eee; }}
        .header {{ text-align: center; padding: 20px; background: linear-gradient(135deg, #16213e, #1a1a2e); border-radius: 10px; margin-bottom: 20px; }}
        .score-big {{ font-size: 48px; font-weight: bold; color: {'#4ade80' if scores['total'] >= 80 else '#fbbf24' if scores['total'] >= 60 else '#ef4444'}; }}
        .section {{ background: #16213e; border-radius: 10px; padding: 20px; margin-bottom: 20px; }}
        .section h2 {{ color: #60a5fa; border-bottom: 2px solid #60a5fa; padding-bottom: 10px; }}
        .finding {{ padding: 15px; margin: 10px 0; border-radius: 8px; }}
        .critical {{ background: rgba(239, 68, 68, 0.2); border-left: 4px solid #ef4444; }}
        .warning {{ background: rgba(251, 191, 36, 0.2); border-left: 4px solid #fbbf24; }}
        .ok {{ background: rgba(74, 222, 128, 0.2); border-left: 4px solid #4ade80; }}
        .info {{ background: rgba(96, 165, 250, 0.2); border-left: 4px solid #60a5fa; }}
        .progress {{ background: #374151; border-radius: 10px; height: 20px; overflow: hidden; }}
        .progress-bar {{ height: 100%; border-radius: 10px; transition: width 0.3s; }}
        table {{ width: 100%; border-collapse: collapse; }}
        th, td {{ padding: 10px; text-align: left; border-bottom: 1px solid #374151; }}
        th {{ background: #1f2937; }}
    </style>
</head>
<body>
    <div class="header">
        <h1>🖥️ DeepSystemAudit Rapport</h1>
        <p>{meta['hostname']} | {meta['date'][:10]} | {meta['windows_version']}</p>
        <div class="score-big">{scores['total']}/100</div>
        <p>Total Ytelsesscore</p>
    </div>
    
    <div class="section">
        <h2>📊 Sammendrag</h2>
        <p>Kritiske funn: <strong style="color:#ef4444">{result['summary']['critical_count']}</strong> | 
           Advarsler: <strong style="color:#fbbf24">{result['summary']['warning_count']}</strong> | 
           OK: <strong style="color:#4ade80">{result['summary']['ok_count']}</strong></p>
    </div>
'''
        
        # Kritiske funn
        if result['critical_findings']:
            html += '''
    <div class="section">
        <h2>⚠️ Kritiske Funn</h2>
'''
            for f in result['critical_findings']:
                html += f'''
        <div class="finding critical">
            <strong>{f['title']}</strong>
            <p>{f['message']}</p>
            {'<p>💡 ' + f['suggestion'] + '</p>' if f['suggestion'] else ''}
        </div>
'''
            html += '    </div>\n'
        
        # Advarsler
        if result['warning_findings']:
            html += '''
    <div class="section">
        <h2>💡 Forbedringstips</h2>
'''
            for f in result['warning_findings'][:10]:
                html += f'''
        <div class="finding warning">
            <strong>{f['title']}</strong>
            <p>{f['message']}</p>
            {'<p>💡 ' + f['suggestion'] + '</p>' if f['suggestion'] else ''}
        </div>
'''
            html += '    </div>\n'
        
        # OK
        if result['ok_findings']:
            html += '''
    <div class="section">
        <h2>✓ Alt OK</h2>
'''
            for f in result['ok_findings'][:10]:
                html += f'''
        <div class="finding ok">
            <strong>{f['title']}</strong>: {f['message']}
        </div>
'''
            html += '    </div>\n'
        
        html += '''
    <div class="section" style="text-align:center; color:#888;">
        <p>Dette scriptet er 100% read-only - ingen endringer ble gjort på systemet</p>
        <p>Generert av DeepSystemAudit v''' + self.VERSION + '''</p>
    </div>
</body>
</html>'''
        
        return html




# ═══════════════════════════════════════════════════════════════════════════════
#                              MAIN ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════

def print_help():
    """Viser hjelpetekst"""
    help_text = """
╔══════════════════════════════════════════════════════════════════════════════╗
║                    DeepSystemAudit - Windows Systemanalyse                    ║
╠══════════════════════════════════════════════════════════════════════════════╣
║                                                                              ║
║  Et omfattende verktøy for å analysere Windows-systemets helse og ytelse.    ║
║                                                                              ║
║  🔒 VIKTIG: Dette scriptet er 100% READ-ONLY                                 ║
║     - Ingen filer endres                                                     ║
║     - Ingen innstillinger modifiseres                                        ║
║     - Kun analyse og forslag                                                 ║
║                                                                              ║
╠══════════════════════════════════════════════════════════════════════════════╣
║  BRUK:                                                                       ║
║    python deep_system_audit.py [alternativer]                                ║
║                                                                              ║
║  ALTERNATIVER:                                                               ║
║    --help, -h      Vis denne hjelpeteksten                                   ║
║    --quick, -q     Hurtigskann (ca. 15 sek) - hopper over dype analyser      ║
║    --json          Output i JSON-format (maskinlesbar)                       ║
║    --html          Output i HTML-format (pen rapport)                        ║
║    --no-color      Deaktiver farger i terminal                               ║
║                                                                              ║
║  EKSEMPLER:                                                                  ║
║    python deep_system_audit.py              # Full analyse med farger        ║
║    python deep_system_audit.py --quick      # Rask analyse                   ║
║    python deep_system_audit.py --json       # JSON-output                    ║
║    python deep_system_audit.py --html > rapport.html  # Lagre HTML           ║
║                                                                              ║
╠══════════════════════════════════════════════════════════════════════════════╣
║  KATEGORIER SOM ANALYSERES (20 stk):                                         ║
║    1. Lagring & Disker         11. Planlagte oppgaver                       ║
║    2. RAM & Minne              12. Tjenester                                ║
║    3. Nettverk                 13. Batteri & Strøm                          ║
║    4. Oppstart                 14. Disk I/O                                 ║
║    5. Windows Bloatware        15. Virtualisering                           ║
║    6. CPU & Temperatur         16. Miljøvariabler                           ║
║    7. Systemintegritet         17. Nettlesere                               ║
║    8. Sikkerhet                18. Lyd                                      ║
║    9. GPU & Grafikk            19. Søkeindeksering                          ║
║   10. Drivere                  20. Krasjanalyse                             ║
║                                                                              ║
╠══════════════════════════════════════════════════════════════════════════════╣
║  TIPS:                                                                       ║
║    • Kjør som Administrator for fullstendig analyse                          ║
║    • Trykk Ctrl+C for å avbryte når som helst                                ║
║                                                                              ║
╚══════════════════════════════════════════════════════════════════════════════╝
"""
    print(help_text)


def main():
    """Hovedfunksjon"""
    # Parse argumenter manuelt (unngå avhengighet av argparse for enklere bruk)
    args = sys.argv[1:]
    
    quick_mode = '--quick' in args or '-q' in args
    json_output = '--json' in args
    html_output = '--html' in args
    no_color = '--no-color' in args
    show_help = '--help' in args or '-h' in args
    
    if show_help:
        print_help()
        return 0
    
    # Bestem output-format
    output_format = 'terminal'
    if json_output:
        output_format = 'json'
    elif html_output:
        output_format = 'html'
    
    # Sjekk at vi er på Windows
    if os.name != 'nt':
        print("⚠️  DeepSystemAudit er designet for Windows.")
        print("   Dette scriptet vil ikke fungere korrekt på andre operativsystemer.")
        print()
        # Fortsett likevel for demo/testing
    
    try:
        audit = DeepSystemAudit(
            quick_mode=quick_mode,
            color_enabled=not no_color and output_format == 'terminal',
            output_format=output_format
        )
        
        result = audit.run()
        
        # Exit code basert på funn
        if result['summary']['critical_count'] > 0:
            return 2  # Kritiske funn
        elif result['summary']['warning_count'] > 5:
            return 1  # Mange advarsler
        return 0  # Alt OK
        
    except KeyboardInterrupt:
        print("\n\n⚠️  Analyse avbrutt av bruker")
        return 130
    except Exception as e:
        print(f"\n❌ En feil oppstod: {e}")
        if '--debug' in args:
            import traceback
            traceback.print_exc()
        return 1


if __name__ == '__main__':
    sys.exit(main())
