"""
Background Analyzer
====================
Arka planda toplu paket analizi yapar.
"""

import re
import time
import logging
from typing import List
from PySide6.QtCore import QThread, Signal

from .analyzer import PackageAnalyzer, AIAnalysis
from .cache import AICache
from ..core.package_manager import Package

logger = logging.getLogger(__name__)


class BackgroundAnalyzerThread(QThread):
    """
    Arka planda paket analizi yapan thread.
    
    Paketleri 10'arlı gruplar halinde analiz eder.
    Her analiz tamamlandığında sinyal gönderir.
    """
    
    # Sinyaller
    progress_updated = Signal(int, int)  # current, total
    package_analyzed = Signal(str, object)  # package_name, AIAnalysis
    batch_completed = Signal(int)  # completed_count
    all_completed = Signal(int)  # total_analyzed
    error_occurred = Signal(str)  # error message
    
    def __init__(self, packages: List[Package], analyzer: PackageAnalyzer, 
                 cache: AICache, batch_size: int = 20, parent=None):
        super().__init__(parent)
        
        self.packages = packages
        self.analyzer = analyzer
        self.cache = cache
        self.batch_size = batch_size
        self._stop_requested = False
    
    def run(self):
        """Thread ana fonksiyonu."""
        total = len(self.packages)
        analyzed = 0
        skipped = 0
        
        logger.info(f"Arka plan analizi başladı: {total} paket")
        
        # Cache'de olmayan paketleri filtrele
        packages_to_analyze = []
        for pkg in self.packages:
            cached = self.cache.get(pkg.name)
            if cached:
                skipped += 1
            else:
                packages_to_analyze.append(pkg)
        
        logger.info(f"{skipped} paket cache'den alındı, {len(packages_to_analyze)} paket analiz edilecek")
        
        # Batch'ler halinde işle
        i = 0
        while i < len(packages_to_analyze):
            if self._stop_requested:
                logger.info("Arka plan analizi durduruldu")
                break
            
            batch = packages_to_analyze[i:i + self.batch_size]
            batch_names = [pkg.name for pkg in batch]
            
            try:
                # Toplu AI analizi yap
                results = self.analyzer.analyze_multiple(batch_names)
                
                if results:
                    for pkg in batch:
                        if pkg.name in results:
                            analysis = results[pkg.name]
                            analyzed += 1
                            self.package_analyzed.emit(pkg.name, analysis)
                else:
                    logger.warning(f"Batch analizi ({i}) boş sonuç döndü. Parse hatası detayları için loglara bakın.")

                # Progress güncelle
                self.progress_updated.emit(analyzed + skipped, total)
                
                # Batch tamamlandı
                self.batch_completed.emit(analyzed)
                i += self.batch_size
                
            except Exception as e:
                error_msg = str(e)
                logger.error(f"Batch analiz hatası: {e}")
                
                # Kota hatası kontrolü (429 RESOURCE_EXHAUSTED) -> Sıfırlanmasını bekle ve devam et
                if "429" in error_msg or "RESOURCE_EXHAUSTED" in error_msg:
                    wait_seconds = 60
                    match = re.search(r"retryDelay['\"]?\s*:\s*['\"]?(\d+(?:\.\d+)?)s", error_msg)
                    if match:
                        wait_seconds = max(10, int(float(match.group(1))) + 5)
                    logger.warning(f"AI Kotası doldu, {wait_seconds} saniye sonra otomatik devam edilecek.")
                    self.error_occurred.emit(f"⏳ Kota doldu! {wait_seconds} sn sonra otomatik devam edecek...")
                    for _ in range(wait_seconds * 2):
                        if self._stop_requested:
                            break
                        time.sleep(0.5)
                    continue
                
                self.error_occurred.emit(error_msg)
                i += self.batch_size
            
            # Rate limit koruması (5 RPM = 12sn/istek, durdurma sinyaline duyarlı bekleme)
            if not self._stop_requested and i < len(packages_to_analyze):
                for _ in range(30):
                    if self._stop_requested:
                        break
                    time.sleep(0.5)
        
        self.all_completed.emit(analyzed)
        logger.info(f"Arka plan analizi tamamlandı: {analyzed} yeni, {skipped} cache'den")
    
    def stop(self):
        """Thread'i durdur."""
        self._stop_requested = True
