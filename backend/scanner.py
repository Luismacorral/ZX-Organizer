import os
import re
from pathlib import Path
from typing import Dict, List, Any, Optional
from collections import defaultdict
from datetime import datetime
import shutil

class DirectoryScanner:
    """Clase para escanear y analizar la estructura de carpetas TOSEC"""
    
    VALID_EXTENSIONS = {'.tap', '.tzx', '.z80', '.sna', '.dsk', '.trd', '.scl', '.mgt', '.img', '.zip'}
    # Extensiones para procesamiento TOSEC (sin .zip ni archivos comprimidos)
    TOSEC_EXTENSIONS = {'.tap', '.tzx', '.z80', '.sna', '.dsk', '.trd', '.scl', '.mgt', '.img'}
    # Archivos comunes que se muestran pero no se procesan automáticamente
    COMMON_EXTENSIONS = {'.pdf', '.jpg', '.jpeg', '.png', '.gif', '.bmp', '.txt', '.doc', '.docx', '.xls', '.xlsx', '.7z', '.rar', '.tar', '.gz'}
    ALL_DISPLAYABLE = VALID_EXTENSIONS | COMMON_EXTENSIONS
    
    # Para TS - nombres con 's' al final
    FILE_TYPES = {
        '.tap': 'TAPs',
        '.tzx': 'TZXs',
        '.z80': 'Z80s',
        '.sna': 'SNAs',
        '.dsk': 'DISCOS',
        '.trd': 'DISCOS',
        '.scl': 'DISCOS',
        '.mgt': 'DISCOS',   # disco +D / DISCiPLE
        '.rom': 'ROMs',
        '.img': 'OTROS',
        '.zip': 'OTROS'
    }
    
    # Para FE - nombres exactos de carpeta (sin 's', sin agrupar discos)
    FILE_TYPES_FE = {
        '.tap': 'TAP',
        '.tzx': 'TZX',
        '.z80': 'Z80',
        '.sna': 'SNA',
        '.dsk': 'DSK',
        '.trd': 'TRD',
        '.scl': 'SCL',
        '.mgt': 'MGT',      # disco +D / DISCiPLE
        '.rom': 'ROM',
        '.img': 'OTROS',
        '.zip': 'OTROS',
    }

    # Virtual roots for Multicopia (to expose multiple base destinations)
    VROOT_FE = "__VROOT_FE__"
    VROOT_TS = "__VROOT_TS__"

    def __init__(self, config: Dict[str, str]):
        self.config = config

    def _configured_version(self) -> str:
        return str(self.config.get('VERSION') or '').strip()

    def _configured_root(self) -> str:
        return str(self.config.get('ROOT_PATH') or r'C:\ZX\TOSEC').rstrip('\\/')

    def _configured_fe_path(self) -> str:
        configured = str(self.config.get('FE_PATH') or '').strip()
        if configured:
            return configured
        ver = self._configured_version()
        return os.path.join(self._configured_root(), f'ZX_v{ver}_FE') if ver else self._configured_root()

    def _configured_ts_path(self) -> str:
        configured = str(self.config.get('TS_PATH') or '').strip()
        if configured:
            return configured
        ver = self._configured_version()
        return os.path.join(self._configured_root(), f'ZX_v{ver}_TS') if ver else self._configured_root()

    def _configured_ts_tosec_subpath(self) -> str:
        configured = str(self.config.get('TS_TOSEC_SUBPATH') or '').strip()
        if configured:
            return configured
        ver = self._configured_version()
        return f'TOSEC_v{ver}' if ver else 'TOSEC'

    def scan_multicopy_sources(self) -> Dict[str, Any]:
        """Escanea múltiples rutas de origen para la pestaña Multicopia."""
        
        # 1. Definir las rutas de origen
        source_paths = [
            self.config.get('TEMP_PATH', 'c:\\ZX\\TOSEC\\TEMP\\'), 
            self._configured_fe_path(),
            self._configured_ts_path()
        ]
        
        all_files: List[Dict[str, Any]] = []
        total_files = 0
        
        for path in source_paths:
            if not os.path.exists(path):
                print(f"Advertencia: Ruta de origen no encontrada: {path}")
                continue

            try:
                for item in os.listdir(path):
                    item_path = os.path.join(path, item)
                    
                    if os.path.isfile(item_path):
                        ext = os.path.splitext(item)[1].lower()
                        
                        # Solo incluir archivos de Spectrum válidos para la Multicopia
                        if ext in self.VALID_EXTENSIONS:
                            file_info = self._parse_tosec_filename(item)
                            
                            all_files.append({
                                'name': item,
                                'extension': ext,
                                'file_type': self.FILE_TYPES.get(ext, 'OTROS'),
                                'size': os.path.getsize(item_path),
                                'tosec_info': file_info,
                                'full_path': item_path,  # CLAVE: Guardamos la ruta completa
                                'source_folder_name': Path(path).name # Nombre de la carpeta de origen (ej. TEMP, ZX_vXX.X_FE)
                            })
                            total_files += 1

            except Exception as e:
                print(f"Error al escanear {path}: {e}")

        return {
            'total_files': total_files,
            'files': all_files
        }
    def _get_multicopy_mirror_bases(self) -> List[str]:
        """Devuelve bases de mirror para Multicopia.

        - Si existe ZX_MIRROR_BASES (separado por ';'), usa ese valor.
        - Si no, usa los defaults esperados.
        """
        raw = (os.environ.get("ZX_MIRROR_BASES") or "").strip()
        if raw:
            return [p.strip().rstrip("\\/") for p in raw.split(";") if p.strip()]
        return [
            r"\\Nasflk01\retro\TOSEC-ZX",
            r"\\Nasflk01\SSDEXT01\TOSEC-ZX",
        ]

    def get_multicopy_virtual_root(self, collection: str) -> Dict[str, Any]:
        """Listado virtual para FE/TS: muestra LOCAL + mirrors como carpetas clicables."""
        coll = (collection or "").upper()
        ver = str(self.config.get("VERSION") or "").strip()

        items: List[Dict[str, Any]] = []

        def _add(label: str, full_path: str):
            if not full_path:
                return
            try:
                if os.path.exists(full_path):
                    items.append({
                        'name': f"{label}  |  {full_path}",
                        'type': 'folder',
                        'path': full_path,
                        'full_path': full_path,
                        'file_count': 0,
                        'has_subfolders': True
                    })
            except Exception:
                return

        if coll == "FE":
            local = self._configured_fe_path()
            _add("LOCAL (C:)", local)

            for base in self._get_multicopy_mirror_bases():
                if not ver:
                    try:
                        bn = os.path.basename(local.rstrip("\\/"))
                        m = re.match(r"^ZX_v(\d+(?:\.\d+)*)_FE$", bn, re.IGNORECASE)
                        ver = m.group(1) if m else ver
                    except Exception:
                        pass
                if ver:
                    p = os.path.join(base, f"ZX_v{ver}_FE")
                    if not os.path.isdir(p):   # la copia puede tener aún otra versión en el nombre
                        import versiones
                        p = versiones.resolve(base, "FE", ver, with_tosec_sub=False) or p
                    label = "NAS_RETRO" if "retro" in base.lower() else ("NAS_SSDEXT01" if "ssdext01" in base.lower() else "MIRROR")
                    _add(label, p)

        elif coll == "TS":
            local = self._configured_ts_path()
            _add("LOCAL (C:)", local)

            for base in self._get_multicopy_mirror_bases():
                if not ver:
                    try:
                        bn = os.path.basename(local.rstrip("\\/"))
                        m = re.match(r"^ZX_v(\d+(?:\.\d+)*)_TS$", bn, re.IGNORECASE)
                        ver = m.group(1) if m else ver
                    except Exception:
                        pass
                if ver:
                    p = os.path.join(base, f"ZX_v{ver}_TS")
                    if not os.path.isdir(p):   # la copia puede tener aún otra versión en el nombre
                        import versiones
                        p = versiones.resolve(base, "TS", ver, with_tosec_sub=False) or p
                    label = "NAS_RETRO" if "retro" in base.lower() else ("NAS_SSDEXT01" if "ssdext01" in base.lower() else "MIRROR")
                    _add(label, p)

        return {
            'path': f'VROOT_{coll}',
            'items': items,
            'total_items': len(items)
        }

    def get_multicopy_roots(self) -> Dict[str, Any]:
        r"""Raíces iniciales para Multicopia.

        FE y TS son raíces *virtuales* (LOCAL + NAS) para que puedas seleccionar:
          - c:\\ZX\\TOSEC\\ZX_vXX.X_FE\\ y TS\\
          - \\Nasflk01\retro\TOSEC-ZX\ZX_vXX.X_FE\\ y TS\\
          - \\Nasflk01\SSDEXT01\TOSEC-ZX\ZX_vXX.X_FE\\ y TS\\
        """
        root_paths = {
            'TEMP': self.config.get('TEMP_PATH', r'c:\\ZX\\TOSEC\\TEMP\\'),
            'FE': self.VROOT_FE,
            'TS': self.VROOT_TS,
            'UPD': self.config.get('UPDATES_TOSEC_PATH', r'c:\\ZX\\TOSEC\\UPDATES_TOSEC\\')
        }

        initial_items = []
        for name, full_path in root_paths.items():
            if name in ('FE', 'TS') or (full_path and os.path.exists(full_path)):
                initial_items.append({
                    'name': f"[{name}]",
                    'type': 'root_collection',
                    'path': full_path,
                    'full_path': full_path,
                    'file_count': 0,
                    'has_subfolders': True
                })

        return {
            'path': 'MULTICOPY_ROOT',
            'items': initial_items,
            'total_items': len(initial_items)
        }

    def scan_root_folders(self, base_path: str, max_depth: int = 3) -> Dict[str, Any]:
        """Escanea las carpetas raíz - CONTEO COMPLETO con os.walk"""
        if not os.path.exists(base_path):
            return {'error': f'La ruta {base_path} no existe', 'folders': []}
        
        try:
            folders = []
            total_files = 0
            
            for item in sorted(os.listdir(base_path)):
                item_path = os.path.join(base_path, item)
                
                if os.path.isdir(item_path):
                    file_count = self._count_all_files(item_path)
                    
                    folders.append({
                        'name': item,
                        'path': item,
                        'type': 'folder',
                        'file_count': file_count,
                        'has_subfolders': self._has_subfolders(item_path)
                    })
                    
                    total_files += file_count
            
            return {
                'base_path': base_path,
                'folders': folders,
                'total_files': total_files,
                'folder_count': len(folders)
            }
        
        except Exception as e:
            return {'error': str(e), 'folders': []}
    
    def _count_all_files(self, path: str) -> int:
        """Conteo COMPLETO de TODOS los archivos usando os.walk"""
        count = 0
        try:
            for root, dirs, files in os.walk(path):
                count += len(files)
        except (PermissionError, OSError):
            pass
        return count
    
    def get_folder_contents(self, folder_path: str, include_files: bool = True, collection: str = None, fast_scan: bool = False) -> Dict[str, Any]:
        """Obtiene el contenido de una carpeta específica"""
        if not os.path.exists(folder_path):
            return {'error': 'Carpeta no encontrada', 'items': []}
        
        try:
            items = []
            file_count = 0
            folder_count = 0
            
            is_ts_collection = collection == 'TS' or (self.config.get('TS_PATH', '') in folder_path)
            
            for item in sorted(os.listdir(folder_path)):
                item_path = os.path.join(folder_path, item)
                
                if os.path.isdir(item_path):
                    if fast_scan:
                        total_files = 0
                        direct_files = 0
                    else:
                        total_files = self._count_all_files(item_path)
                        direct_files = self._count_direct_files(item_path)
                    
                    if is_ts_collection and not fast_scan:
                        near_limit = direct_files >= 200
                        at_limit = direct_files >= 230
                    else:
                        near_limit = False
                        at_limit = False
                    
                    is_range = self._is_range_folder(item)
                    
                    items.append({
                        'name': item,
                        'type': 'folder',
                        'file_count': total_files,
                        'direct_files': direct_files,
                        'near_limit': near_limit,
                        'at_limit': at_limit,
                        'is_range': is_range,
                        'path': item,
                        'full_path': item_path
                    })
                    folder_count += 1
                
                elif include_files:
                    ext = os.path.splitext(item)[1].lower()
                    
                    if ext in self.ALL_DISPLAYABLE:
                        is_spectrum_file = ext in self.VALID_EXTENSIONS
                        is_common_file = ext in self.COMMON_EXTENSIONS
                        
                        file_info = self._parse_tosec_filename(item) if is_spectrum_file else None
                        
                        if is_spectrum_file:
                            file_type = self.FILE_TYPES.get(ext, 'OTROS')
                        else:
                            file_type = ext.upper().replace('.', '')
                        
                        items.append({
                            'name': item,
                            'type': 'file',
                            'extension': ext,
                            'file_type': file_type,
                            'size': os.path.getsize(item_path),
                            'tosec_info': file_info,
                            'is_spectrum': is_spectrum_file,
                            'is_common': is_common_file,
                            'can_open': is_common_file,
                            'can_emulate': is_spectrum_file,
                            'full_path': item_path,
                            'path': item
                        })
                        file_count += 1
            
            # Ordenar: primero carpetas, luego archivos (ambos alfabéticamente)
            folders = sorted([i for i in items if i['type'] == 'folder'], key=lambda x: x['name'].lower())
            files = sorted([i for i in items if i['type'] == 'file'], key=lambda x: x['name'].lower())
            items_sorted = folders + files
            
            return {
                'path': folder_path,
                'items': items_sorted,
                'file_count': file_count,
                'folder_count': folder_count,
                'total_items': len(items_sorted)
            }
        
        except Exception as e:
            return {'error': str(e), 'items': []}

    def scan_temp_files(self, temp_path: str) -> Dict[str, Any]:
        """Escanea archivos en TEMP - solo archivos TOSEC válidos"""
        if not os.path.exists(temp_path):
            return {'error': 'Carpeta TEMP no encontrada', 'files': []}
        
        try:
            files = []
            
            for item in os.listdir(temp_path):
                item_path = os.path.join(temp_path, item)
                
                if os.path.isfile(item_path):
                    ext = os.path.splitext(item)[1].lower()
                    
                    # Solo mostrar archivos TOSEC válidos (sin .zip, .7z, .txt, etc.)
                    if ext in self.TOSEC_EXTENSIONS:
                        tosec_info = self._parse_tosec_filename(item)
                        suggested_paths = self._suggest_destination(tosec_info, ext, item)
                        
                        files.append({
                            'name': item,
                            'extension': ext,
                            'file_type': self.FILE_TYPES.get(ext, 'OTROS'),
                            'size': os.path.getsize(item_path),
                            'tosec_info': tosec_info,
                            'suggested_paths': suggested_paths,
                            'is_spectrum': True,
                            'is_common': False,
                            'can_delete': True,
                            'can_emulate': ext in {'.tap', '.tzx', '.z80', '.sna'},
                            'full_path': item_path,
                            'status': 'pending'
                        })
            
            return {
                'path': temp_path,
                'files': files,
                'total_files': len(files)
            }
        
        except Exception as e:
            return {'error': str(e), 'files': []}
    
    def delete_temp_file(self, filename: str) -> Dict[str, Any]:
        """Elimina un archivo de TEMP"""
        file_path = os.path.join(self.config['TEMP_PATH'], filename)
        
        if not os.path.exists(file_path):
            return {'success': False, 'error': 'Archivo no encontrado'}
        
        try:
            os.remove(file_path)
            return {'success': True, 'message': f'Archivo {filename} eliminado'}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def copy_file_to_destinations(self, source_file: str, destinations: List[str], collection: str) -> Dict[str, Any]:
        """Copia un archivo a múltiples destinos"""
        results = {
            'success': [],
            'errors': [],
            'file': os.path.basename(source_file)
        }
        
        if not os.path.exists(source_file):
            results['errors'].append(f"Archivo origen no existe: {source_file}")
            return results
        
        # Para TS, incluir la subcarpeta TOSEC de la versión detectada
        if collection == 'FE':
            base_path = self.config['FE_PATH']
        else:  # TS
            base_path = os.path.join(self.config['TS_PATH'], self._configured_ts_tosec_subpath())
        
        for dest_path in destinations:
            try:
                full_dest_path = os.path.join(base_path, dest_path)
                dest_dir = os.path.dirname(full_dest_path)
                
                os.makedirs(dest_dir, exist_ok=True)
                shutil.copy2(source_file, full_dest_path)
                results['success'].append(dest_path)
                
            except Exception as e:
                results['errors'].append(f"Error copiando a {dest_path}: {str(e)}")
        
        return results
    
    def _write_copy_log(self, collection: str, filename: str, destinations: List[str]) -> str:
        """
        Escribe un archivo de log con los destinos de copia.
        Formato: COLECCION_YYYY-MM-DD_HH-MM.txt (agrupa por minuto)
        Retorna la ruta del archivo de log creado.
        """
        if not destinations:
            return ""
        
        # Crear nombre de archivo con fecha y hora (sin segundos para agrupar)
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        log_filename = f"{collection}_{timestamp}.txt"
        
        # Guardar en la carpeta TEMP
        log_path = os.path.join(self.config['TEMP_PATH'], log_filename)
        
        try:
            # Si ya existe un log con el mismo timestamp, añadir al existente
            file_exists = os.path.exists(log_path)
            
            with open(log_path, 'a', encoding='utf-8') as f:
                if not file_exists:
                    f.write(f"# Log de copias a {collection}\n")
                    f.write(f"# Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    f.write(f"# {'='*60}\n\n")
                
                f.write(f"Archivo: {filename}\n")
                f.write(f"Destinos:\n")
                for dest in destinations:
                    f.write(f"  -> {dest}\n")
                f.write("\n")
            
            print(f"[LOG] Escrito log en: {log_path}")
            return log_path
        except Exception as e:
            print(f"[LOG ERROR] Error escribiendo log: {e}")
            return ""
    
    def copy_file_to_updates_tosec(self, source_file: str, destinations: List[str], collection: str, updates_base: str) -> Dict[str, Any]:
        """Copia a la carpeta de UPDATES_TOSEC de la versión configurada.

        No selecciona la primera carpeta FE/TS encontrada, porque podría pertenecer
        a una versión anterior. Si la estructura de la versión actual aún no existe,
        se crea automáticamente.
        """
        results = {
            'success': [],
            'errors': [],
            'file': os.path.basename(source_file)
        }

        if not os.path.exists(source_file):
            results['errors'].append(f"Archivo origen no existe: {source_file}")
            return results

        ver = self._configured_version()
        if not ver:
            results['errors'].append('No hay una versión TOSEC configurada')
            return results

        if collection == 'FE':
            base_path = os.path.join(updates_base, f'ZX_v{ver}_FE')
        else:
            base_path = os.path.join(
                updates_base,
                f'ZX_v{ver}_TS',
                self._configured_ts_tosec_subpath(),
            )

        try:
            os.makedirs(base_path, exist_ok=True)
        except Exception as e:
            results['errors'].append(f"No se pudo crear la ruta {base_path}: {e}")
            return results

        for dest_path in destinations:
            try:
                full_dest_path = os.path.join(base_path, dest_path)
                dest_dir = os.path.dirname(full_dest_path)
                os.makedirs(dest_dir, exist_ok=True)
                shutil.copy2(source_file, full_dest_path)
                results['success'].append(dest_path)
            except Exception as e:
                results['errors'].append(f"Error copiando a {dest_path}: {str(e)}")

        return results

    def process_temp_file(self, filename: str, selected_destinations: Dict[str, List[str]]) -> Dict[str, Any]:
        """Procesa un archivo de TEMP y genera log de copias"""
        source_file = os.path.join(self.config['TEMP_PATH'], filename)
        
        results = {
            'filename': filename,
            'FE': {'success': [], 'errors': []},
            'TS': {'success': [], 'errors': []},
            'overall_success': False,
            'logs': []
        }
        
        if 'FE' in selected_destinations and selected_destinations['FE']:
            fe_results = self.copy_file_to_destinations(source_file, selected_destinations['FE'], 'FE')
            results['FE'] = fe_results
            # Escribir log si hubo copias exitosas
            if fe_results.get('success'):
                log_path = self._write_copy_log('FE', filename, fe_results['success'])
                if log_path:
                    results['logs'].append(log_path)
        
        if 'TS' in selected_destinations and selected_destinations['TS']:
            ts_results = self.copy_file_to_destinations(source_file, selected_destinations['TS'], 'TS')
            results['TS'] = ts_results
            # Escribir log si hubo copias exitosas
            if ts_results.get('success'):
                log_path = self._write_copy_log('TS', filename, ts_results['success'])
                if log_path:
                    results['logs'].append(log_path)
        
        total_success = len(results['FE'].get('success', [])) + len(results['TS'].get('success', []))
        results['overall_success'] = total_success > 0
        
        return results
    
    def _count_files_limited(self, path: str, max_depth: int = 3, current_depth: int = 0) -> int:
        """Cuenta archivos con límite de profundidad"""
        if current_depth >= max_depth:
            return 0
        
        count = 0
        try:
            for item in os.listdir(path):
                item_path = os.path.join(path, item)
                
                if os.path.isfile(item_path):
                    count += 1
                elif os.path.isdir(item_path):
                    count += self._count_files_limited(item_path, max_depth, current_depth + 1)
        except (PermissionError, OSError):
            pass
        
        return count
    
    def _count_direct_files(self, path: str) -> int:
        """Cuenta solo archivos directos"""
        count = 0
        try:
            for item in os.listdir(path):
                if os.path.isfile(os.path.join(path, item)):
                    count += 1
        except (PermissionError, OSError):
            pass
        return count
    
    def _has_subfolders(self, path: str) -> bool:
        """Verifica si tiene subcarpetas"""
        try:
            for item in os.listdir(path):
                if os.path.isdir(os.path.join(path, item)):
                    return True
        except (PermissionError, OSError):
            pass
        return False
    
    def _is_range_folder(self, folder_name: str) -> bool:
        """
        Detecta carpeta de rango alfabético REAL.
        Formatos válidos:
        - Con corchetes: "[A - ADVEN]", "[ARCTIC - ASTRO]" (FE)
        - Sin corchetes con espacios: "A - ADVENTURER", "ARCTIC - ASTRO" (TS 00 CARPETAS, ALFABETO CLASICOS)
        - Sin espacios: "A-AL", "AM-AZ", "B-BLO", "M-Z", "123-L" (TS ALFABETO HOMEBREW, AÑOS)
        NO detecta:
        - Nombres de juegos como "R-TYPE", "3-D POOL", "VOLCANO - THE ACTION GAME", "VEC - MAN"
        """
        # Quitar corchetes si los tiene para analizar el contenido
        clean_name = folder_name.strip('[]').strip()
        
        # Patrón para rangos con espacios alrededor del guión (prioridad)
        # Formato: "ALGO - ALGO" donde cada parte es alfanumérica
        spaced_pattern = r'^([A-Z0-9][A-Z0-9 ]{0,15})\s+-\s+([A-Z0-9][A-Z0-9 ]{0,15})$'
        match = re.match(spaced_pattern, clean_name, re.IGNORECASE)
        if match:
            part1 = match.group(1).strip().upper()
            part2 = match.group(2).strip().upper()
            
            # Si alguna parte tiene más de 2 palabras, NO es rango (es nombre de juego)
            words1 = part1.split()
            words2 = part2.split()
            if len(words1) > 2 or len(words2) > 2:
                return False
            
            # Si la segunda parte tiene palabras muy largas (>10 chars), probablemente es nombre de juego
            if any(len(w) > 10 for w in words2):
                return False
            
            # VALIDACIÓN CLAVE: En un rango alfabético real, la segunda parte debe:
            # 1. Empezar con la misma letra que la primera parte, O
            # 2. Empezar con una letra posterior alfabéticamente
            # Esto descarta "VEC - MAN" (V vs M), "V - THE" (V vs T)
            first_char_1 = part1[0] if part1 else ''
            first_char_2 = part2[0] if part2 else ''

            # Si ambos empiezan por letra:
            # - Permitimos rangos tipo "M - Z" (ambos de 1 char)
            # - Pero si alguna parte tiene mas de 1 caracter, exigir misma letra inicial
            #   para evitar falsos positivos con titulos tipo "QUIVIRA - THE ADVENTURE"
            if first_char_1.isalpha() and first_char_2.isalpha():
                if (len(part1) > 1 or len(part2) > 1) and first_char_1 != first_char_2:
                    return False
            
            # Si ambos empiezan por letra
            if first_char_1.isalpha() and first_char_2.isalpha():
                # La segunda parte debe empezar por la misma letra o posterior
                if first_char_2 < first_char_1:
                    return False
            
            # Si la primera es número y la segunda letra, es válido (ej: "123 - 3D LUN")
            # Si ambos son números, es válido
                
            return True
        
        # Patrón para rangos cortos sin espacios
        # SOLO si ambas partes son cortas (max 3 chars) para evitar "R-TYPE"
        # Formato: LETRAS/NUMEROS(1-3) - LETRAS(1-3)
        short_pattern = r'^([A-Z0-9]{1,3})-([A-Z]{1,3})$'
        short_match = re.match(short_pattern, clean_name, re.IGNORECASE)
        if short_match:
            part1 = short_match.group(1).upper()
            part2 = short_match.group(2).upper()
            
            # Aplicar la misma validación de orden alfabético
            first_char_1 = part1[0] if part1 else ''
            first_char_2 = part2[0] if part2 else ''

            # Si ambos empiezan por letra:
            # - Permitimos rangos tipo "M - Z" (ambos de 1 char)
            # - Pero si alguna parte tiene mas de 1 caracter, exigir misma letra inicial
            #   para evitar falsos positivos con titulos tipo "QUIVIRA - THE ADVENTURE"
            if first_char_1.isalpha() and first_char_2.isalpha():
                if (len(part1) > 1 or len(part2) > 1) and first_char_1 != first_char_2:
                    return False
            
            # Si ambos empiezan por letra, verificar orden
            if first_char_1.isalpha() and first_char_2.isalpha():
                if first_char_2 < first_char_1:
                    return False  # "VEC-MAN" falla aquí: M < V
            
            return True
        
        return False
    
    def _parse_range_folder(self, folder_name: str) -> tuple:
        """Parsea carpeta de rango - quita corchetes si los tiene"""
        clean_name = folder_name.strip('[]').strip()
        
        # Primero intentar con espacios alrededor del guión
        if ' - ' in clean_name:
            parts = clean_name.split(' - ')
            if len(parts) >= 2:
                return (parts[0].strip().upper(), parts[1].strip().upper())
        
        # Luego intentar sin espacios (formato A-AL, AM-AZ, 123-L, etc.)
        # Buscar el guión que NO esté al inicio
        match = re.match(r'^([A-Z0-9]+)-([A-Z0-9]+)$', clean_name, re.IGNORECASE)
        if match:
            return (match.group(1).upper(), match.group(2).upper())
        
        return (clean_name.upper(), clean_name.upper())

    def _longest_common_prefix(self, s1: str, s2: str) -> str:
        """Calcula prefijo común más largo"""
        min_len = min(len(s1), len(s2))
        for i in range(min_len):
            if s1[i] != s2[i]:
                return s1[:i]
        return s1[:min_len]

    def _find_game_folder(self, base_path: str, title: str) -> Optional[str]:
        """
        Busca la carpeta específica del juego dentro de un directorio.
        SOLO devuelve coincidencia EXACTA para evitar meter archivos en carpetas incorrectas.
        Si no existe la carpeta exacta, devuelve None para que se cree una nueva.
        """
        if not os.path.exists(base_path):
            return None
        
        try:
            subfolders = [f for f in os.listdir(base_path) if os.path.isdir(os.path.join(base_path, f))]
            
            if not subfolders:
                return None
            
            title_upper = title.upper().strip()
            
            for folder in subfolders:
                # Ignorar carpetas de rango
                if self._is_range_folder(folder):
                    continue
                
                # Extraer nombre limpio de la carpeta (quitar corchetes si los tiene)
                folder_name = folder.strip('[]').upper().strip()
                
                # SOLO coincidencia exacta
                if folder_name == title_upper:
                    return folder
            
            # No se encontró coincidencia exacta
            return None
            
        except (PermissionError, OSError):
            pass
        
        return None

    def _find_range_folder(self, base_path: str, title: str) -> Optional[str]:
        """Busca carpeta de rango correcta - el título debe estar entre START y END del rango"""
        if not os.path.exists(base_path):
            return None
        
        try:
            subfolders = [f for f in os.listdir(base_path) if os.path.isdir(os.path.join(base_path, f))]
            range_folders = [f for f in subfolders if self._is_range_folder(f)]
            
            if not range_folders:
                return None
            
            title_upper = title.upper().strip()
            sorted_ranges = sorted(range_folders)
            
            # Buscar el rango donde START <= title <= END
            for folder in sorted_ranges:
                start, end = self._parse_range_folder(folder)
                
                # Comparar el título con el rango
                # El título debe ser >= start y <= end (o empezar con algo <= end)
                if title_upper >= start:
                    # Verificar si está dentro del rango
                    # Comparamos solo los primeros N caracteres donde N = len(end)
                    title_prefix = title_upper[:len(end)] if len(title_upper) > len(end) else title_upper
                    
                    if title_prefix <= end:
                        return folder
                    
                    # Si el título es mayor que end, podría estar en el siguiente rango
                    # Continuamos buscando
            
            # Si no encontro rango exacto, no forzar un rango
            return None
                    
        except (PermissionError, OSError):
            pass
        
        return None

    def _disks_folder_name(self, year_path: str) -> str:
        """Carpeta de discos de un año de FE: '_DISCOS' (sale encima de los rangos, p. ej. en 2026)
        o 'DISCOS'. Se usa la que exista; si no hay ninguna, '_DISCOS' cuando el año está
        repartido en rangos alfabéticos y 'DISCOS' cuando no."""
        try:
            subs = [f for f in os.listdir(year_path) if os.path.isdir(os.path.join(year_path, f))]
        except OSError:
            return "DISCOS"
        low = {f.upper(): f for f in subs}
        if "_DISCOS" in low:
            return low["_DISCOS"]
        if "DISCOS" in low:
            return low["DISCOS"]
        return "_DISCOS" if any(self._is_range_folder(f) for f in subs) else "DISCOS"

    def _find_letter_range_folder(self, base_path: str, title: str) -> Optional[str]:
        """
        Busca carpeta de rango por letra inicial (123-L o M-Z)
        Para la estructura de AÑOS (TS, y en FE los años repartidos en rangos)
        """
        if not os.path.exists(base_path):
            return None
        
        try:
            subfolders = [f for f in os.listdir(base_path) if os.path.isdir(os.path.join(base_path, f))]
            range_folders = [f for f in subfolders if self._is_range_folder(f)]
            
            if not range_folders:
                return None
            
            # Obtener primera letra/carácter del título
            first_char = ''
            for char in title.upper():
                if char.isalnum():
                    first_char = char
                    break
            
            if not first_char:
                first_char = '1'
            
            # Buscar en qué rango cae
            for folder in sorted(range_folders):
                start, end = self._parse_range_folder(folder)
                
                # Comparar solo el primer carácter
                start_char = start[0] if start else ''
                end_char = end[-1] if end else ''  # Usar último carácter del end para rangos como "123-L"
                
                # Si el título empieza por número
                if first_char.isdigit():
                    # Va al rango que empiece por número (123-L)
                    if start_char.isdigit():
                        return folder
                else:
                    # Si es letra
                    # Caso especial: 123-L incluye números Y letras A-L
                    if start_char.isdigit() and end_char.isalpha():
                        if 'A' <= first_char <= end_char.upper():
                            return folder
                    # Caso normal: M-Z
                    elif start_char.isalpha() and end_char.isalpha():
                        if start_char.upper() <= first_char <= end_char.upper():
                            return folder
            
            # Si no encontró, devolver el último rango (M-Z normalmente)
            return sorted(range_folders)[-1] if range_folders else None
                    
        except (PermissionError, OSError):
            pass
        
        return None

    def _parse_tosec_filename(self, filename: str) -> Dict[str, Any]:
        """Parsea nombre de archivo TOSEC"""
        pattern = r'^(?P<title>.*?)\s*\((?P<year>\d{4}(?:-\d{4})?|19xx|20xx)\)\((?P<publisher>.*?)\)'
        match = re.match(pattern, filename)
        
        if match:
            info = match.groupdict()
            year_str = info['year'].lower()
            
            if 'xx' in year_str:
                category = 'unknown'
                year_int = 0
                years = []
            else:
                years = []
                try:
                    if '-' in year_str:
                        parts = year_str.split('-')
                        start_year = int(parts[0])
                        end_year = int(parts[1])
                        years = [start_year, end_year]
                        year_int = start_year
                    else:
                        year_int = int(year_str)
                        years = [year_int]
                    
                    has_classic = any(1982 <= y <= 1993 for y in years)
                    has_homebrew = any(y >= 1994 for y in years)
                    
                    if has_classic and has_homebrew:
                        category = 'both'
                    elif has_classic:
                        category = 'classic'
                    elif has_homebrew:
                        category = 'homebrew'
                    else:
                        category = 'unknown'
                except ValueError:
                    year_int = 0
                    category = 'unknown'
                    years = []
            
            # Etiquetas extra (p.ej. (16K), (128K), (EN), etc.)
            base_name = os.path.splitext(filename)[0]
            paren_groups = re.findall(r'\(([^()]*)\)', base_name)
            extra_tags = []
            if len(paren_groups) >= 3:
                extra_tags = [t.strip().upper() for t in paren_groups[2:] if t and t.strip()]

            return {
                'title': info['title'].strip(),
                'year': info['year'],
                'year_int': year_int,
                'years': years,
                'publisher': info['publisher'].strip(),
                'tags': extra_tags,
                'category': category,
                'is_tosec': True
            }
        
        return {
            'title': os.path.splitext(filename)[0],
            'year': 'unknown',
            'year_int': 0,
            'years': [],
            'publisher': 'unknown',
            'tags': [],
            'category': 'unknown',
            'is_tosec': False
        }

    def _create_game_folder_name(self, title: str) -> str:
        """Crea nombre de carpeta del juego"""
        clean = title.strip()
        
        # Eliminar sufijos de versión (v1.0, v2 beta, etc.)
        clean = re.sub(r'\s+v\.?\s?\d+(\.\d+)*(\s?beta|\s?alpha)?$', '', clean, flags=re.IGNORECASE).strip()
        
        # Eliminar sufijos de parte/episodio con guión: "- Parte 01", "- Part 2", "- Episode 3"
        clean = re.sub(r'\s*-\s*(parte|part|episode|ep|capitulo|chapter)\s*\d+.*$', '', clean, flags=re.IGNORECASE).strip()
        
        # Eliminar sufijos de parte sin guión: "Parte 01", "Part 2"
        clean = re.sub(r'\s+(parte|part|episode|ep|capitulo|chapter)\s*\d+.*$', '', clean, flags=re.IGNORECASE).strip()
        
        # NO eliminamos números de secuela (2, 3, II, III) porque son parte del nombre
        # Ejemplo: "Cursed Castle 2" debe quedarse como "CURSED CASTLE 2"
        
        # Eliminar caracteres no válidos para nombres de carpeta
        clean = re.sub(r'[<>:"/\\|?*]', '_', clean)
        
        return clean.upper()

    def _get_initial_letter(self, title: str) -> str:
        """Obtiene letra inicial"""
        if not title:
            return '123'
        for char in title:
            if char.isalpha():
                return char.upper()
            elif char.isdigit():
                return '123'
        return '123'
    
    def _get_decade_range(self, year: int) -> str:
        """Calcula el rango de carpeta para agrupar por décadas.

        Nota importante (HOMEBREW):
        - Para 1994-1999 se usa "1994-1999" (NO "1990-1999"), porque la colección
          HOMEBREW empieza en 1994.
        - A partir de 2000 se usan décadas normales: 2000-2009, 2010-2019, 2020-2029, etc.
        """
        if year <= 0:
            return "19XX"
        if 1994 <= year <= 1999:
            return "1994-1999"
        if year < 1980:
            return "19XX"
        start = (year // 10) * 10
        end = start + 9
        return f"{start}-{end}"

    def _suggest_destination(self, tosec_info: Dict[str, Any], extension: str, original_filename: str) -> Dict[str, List[str]]:
        """Sugiere rutas de destino - CORREGIDO para rangos en AÑOS de TS"""
        title = tosec_info.get('title', '').strip()
        years = tosec_info.get('years', [])
        year_int = tosec_info.get('year_int', 0)
        file_type_ts = self.FILE_TYPES.get(extension, 'OTROS')  # Para TS (TAPs, TZXs, DISCOS...)
        file_type_fe = self.FILE_TYPES_FE.get(extension, 'OTROS')  # Para FE (TAP, TZX, DSK...)
        
        letter = self._get_initial_letter(title)
        game_folder = self._create_game_folder_name(title)
        filename = original_filename
        
        suggestions = {'FE': [], 'TS': []}
        
        if not years and year_int > 0:
            years = [year_int]
        
        # --- Selecciones especiales por etiqueta (no reemplaza los destinos normales) ---
        tags = set(tosec_info.get('tags', []) or [])
        is_16k = '16K' in tags
        if is_16k:
            years_for_16k = years if years else ([year_int] if year_int else [])
            for y in years_for_16k:
                if y and y > 0:
                    suggestions['FE'].append(f"05 SELECCIONES/MISCELANEA/16K GAMES/{y}/{filename}")
                    suggestions['TS'].append(f"04 SELECCIONES/MISCELANEA/16K GAMES/{y}/{filename}")

        # === DESTINOS FE (usa file_type_fe: TAP, TZX, DSK, etc.) ===
        suggestions['FE'].append(f"00 TOSEC ALL/ALFABETO TOSEC/{letter}/{filename}")
        
        # 00 TOSEC ALL/CARPETAS - Buscar carpeta del juego
        fe_carpetas_path = os.path.join(self.config['FE_PATH'], "00 TOSEC ALL/CARPETAS", letter)
        fe_game_folder = self._find_game_folder(fe_carpetas_path, title)
        if fe_game_folder:
            suggestions['FE'].append(f"00 TOSEC ALL/CARPETAS/{letter}/{fe_game_folder}/{filename}")
        else:
            suggestions['FE'].append(f"00 TOSEC ALL/CARPETAS/{letter}/{game_folder}/{filename}")
        
        suggestions['FE'].append(f"00 TOSEC ALL/TIPOS DE ARCHIVO/{file_type_fe}/{letter}/{filename}")
        
        # Discos (.dsk, .trd, .scl, .mgt) en 01 AÑOS de FE: van a una carpeta DISCOS
        #   clásicos -> <año>/<letra>/DISCOS     homebrew -> <año>/DISCOS (fuera de los rangos)
        is_disk = (file_type_ts == 'DISCOS')
        for year in years:
            if 1982 <= year <= 1993:
                if is_disk:
                    suggestions['FE'].append(f"01 AÑOS/1982-1993 CLASICOS/{year}/{letter}/DISCOS/{filename}")
                else:
                    suggestions['FE'].append(f"01 AÑOS/1982-1993 CLASICOS/{year}/{letter}/{filename}")
            elif year >= 1994:
                decade = self._get_decade_range(year)
                # Si el año está repartido en rangos ([123-D], [E-L]...), usar el que toque,
                # igual que en TS. Si no hay rangos, el archivo va suelto en la carpeta del año.
                fe_homebrew_year_path = os.path.join(self.config['FE_PATH'], f"01 AÑOS/1994-20XX HOMEBREW/{decade}/{year}")
                fe_letter_range = None if is_disk else self._find_letter_range_folder(fe_homebrew_year_path, title)
                if is_disk:
                    disks = self._disks_folder_name(fe_homebrew_year_path)
                    suggestions['FE'].append(f"01 AÑOS/1994-20XX HOMEBREW/{decade}/{year}/{disks}/{filename}")
                elif fe_letter_range:
                    suggestions['FE'].append(f"01 AÑOS/1994-20XX HOMEBREW/{decade}/{year}/{fe_letter_range}/{filename}")
                else:
                    suggestions['FE'].append(f"01 AÑOS/1994-20XX HOMEBREW/{decade}/{year}/{filename}")
        
        # 02 CLASICOS FE - Usa file_type_ts (TAPs, TZXs, DISCOS) igual que TS
        if any(1982 <= y <= 1993 for y in years):
            fe_classic_path = os.path.join(self.config['FE_PATH'], "02 CLASICOS/ALFABETO CLASICOS", letter, file_type_ts)
            range_folder = self._find_range_folder(fe_classic_path, title)
            if range_folder:
                # Buscar subcarpeta del juego dentro del rango
                game_subfolder = self._find_game_folder(os.path.join(fe_classic_path, range_folder), title)
                if game_subfolder:
                    suggestions['FE'].append(f"02 CLASICOS/ALFABETO CLASICOS/{letter}/{file_type_ts}/{range_folder}/{game_subfolder}/{filename}")
                else:
                    suggestions['FE'].append(f"02 CLASICOS/ALFABETO CLASICOS/{letter}/{file_type_ts}/{range_folder}/{filename}")
            else:
                # Buscar subcarpeta del juego directamente
                game_subfolder = self._find_game_folder(fe_classic_path, title)
                if game_subfolder:
                    suggestions['FE'].append(f"02 CLASICOS/ALFABETO CLASICOS/{letter}/{file_type_ts}/{game_subfolder}/{filename}")
                else:
                    suggestions['FE'].append(f"02 CLASICOS/ALFABETO CLASICOS/{letter}/{file_type_ts}/{filename}")
        
        if any(y >= 1994 for y in years):
            suggestions['FE'].append(f"03 HOMEBREW/ALFABETO HOMEBREW/{letter}/{filename}")
        
        # === DESTINOS TS (usa file_type_ts: TAPs, TZXs, DISCOS...) ===
        ts_base = self.config.get('TS_TOSEC_SUBPATH', 'TOSEC')
        
        # 00 CARPETAS - Detección dinámica de rangos
        # Si la carpeta tiene subcarpetas de rango, las usa. Si no, va directo a carpeta del juego.
        ts_carpetas_path = os.path.join(self.config['TS_PATH'], ts_base, "00 CARPETAS", letter)
        range_folder_carpetas = self._find_range_folder(ts_carpetas_path, title)
        
        if range_folder_carpetas:
            # Hay rangos - buscar carpeta del juego dentro del rango
            game_subfolder = self._find_game_folder(os.path.join(ts_carpetas_path, range_folder_carpetas), title)
            if game_subfolder:
                suggestions['TS'].append(f"00 CARPETAS/{letter}/{range_folder_carpetas}/{game_subfolder}/{filename}")
            else:
                suggestions['TS'].append(f"00 CARPETAS/{letter}/{range_folder_carpetas}/{game_folder}/{filename}")
        else:
            # No hay rangos - carpeta del juego directamente
            game_subfolder = self._find_game_folder(ts_carpetas_path, title)
            if game_subfolder:
                suggestions['TS'].append(f"00 CARPETAS/{letter}/{game_subfolder}/{filename}")
            else:
                suggestions['TS'].append(f"00 CARPETAS/{letter}/{game_folder}/{filename}")
        
        # 01 AÑOS
        for year in years:
            if 1982 <= year <= 1993:
                ts_year_path = os.path.join(self.config['TS_PATH'], ts_base, "01 AÑOS/1982-1993 CLASICOS", str(year), letter, file_type_ts)
                range_folder = self._find_range_folder(ts_year_path, title)
                if range_folder:
                    suggestions['TS'].append(f"01 AÑOS/1982-1993 CLASICOS/{year}/{letter}/{file_type_ts}/{range_folder}/{filename}")
                else:
                    suggestions['TS'].append(f"01 AÑOS/1982-1993 CLASICOS/{year}/{letter}/{file_type_ts}/{filename}")
                    
            elif year >= 1994:
                decade = self._get_decade_range(year)
                ts_homebrew_year_path = os.path.join(self.config['TS_PATH'], ts_base, f"01 AÑOS/1994-20XX HOMEBREW/{decade}/{year}/{file_type_ts}")
                letter_range = self._find_letter_range_folder(ts_homebrew_year_path, title)
                
                if letter_range:
                    suggestions['TS'].append(f"01 AÑOS/1994-20XX HOMEBREW/{decade}/{year}/{file_type_ts}/{letter_range}/{filename}")
                else:
                    suggestions['TS'].append(f"01 AÑOS/1994-20XX HOMEBREW/{decade}/{year}/{file_type_ts}/{filename}")
        
        # 02 CLASICOS - Buscar carpeta de rango Y subcarpeta del juego
        if any(1982 <= y <= 1993 for y in years):
            ts_classic_path = os.path.join(self.config['TS_PATH'], ts_base, "02 CLASICOS/ALFABETO CLASICOS", letter, file_type_ts)
            range_folder = self._find_range_folder(ts_classic_path, title)
            if range_folder:
                # Buscar subcarpeta del juego dentro del rango
                game_subfolder = self._find_game_folder(os.path.join(ts_classic_path, range_folder), title)
                if game_subfolder:
                    suggestions['TS'].append(f"02 CLASICOS/ALFABETO CLASICOS/{letter}/{file_type_ts}/{range_folder}/{game_subfolder}/{filename}")
                else:
                    suggestions['TS'].append(f"02 CLASICOS/ALFABETO CLASICOS/{letter}/{file_type_ts}/{range_folder}/{filename}")
            else:
                # Buscar subcarpeta del juego directamente
                game_subfolder = self._find_game_folder(ts_classic_path, title)
                if game_subfolder:
                    suggestions['TS'].append(f"02 CLASICOS/ALFABETO CLASICOS/{letter}/{file_type_ts}/{game_subfolder}/{filename}")
                else:
                    suggestions['TS'].append(f"02 CLASICOS/ALFABETO CLASICOS/{letter}/{file_type_ts}/{filename}")
        
        # 03 HOMEBREW
        if any(y >= 1994 for y in years):
            ts_homebrew_path = os.path.join(self.config['TS_PATH'], ts_base, "03 HOMEBREW/ALFABETO HOMEBREW", letter, file_type_ts)
            range_folder = self._find_range_folder(ts_homebrew_path, title)
            if range_folder:
                game_subfolder = self._find_game_folder(os.path.join(ts_homebrew_path, range_folder), title)
                if game_subfolder:
                    suggestions['TS'].append(f"03 HOMEBREW/ALFABETO HOMEBREW/{letter}/{file_type_ts}/{range_folder}/{game_subfolder}/{filename}")
                else:
                    suggestions['TS'].append(f"03 HOMEBREW/ALFABETO HOMEBREW/{letter}/{file_type_ts}/{range_folder}/{filename}")
            else:
                game_subfolder = self._find_game_folder(ts_homebrew_path, title)
                if game_subfolder:
                    suggestions['TS'].append(f"03 HOMEBREW/ALFABETO HOMEBREW/{letter}/{file_type_ts}/{game_subfolder}/{filename}")
                else:
                    suggestions['TS'].append(f"03 HOMEBREW/ALFABETO HOMEBREW/{letter}/{file_type_ts}/{filename}")

        # --- Ordenar destinos para mostrarlos por grupos (00,01,02,03,04,05...) ---
        def _prio(p: str) -> int:
            m = re.match(r'^(\d{2})\b', p.strip())
            return int(m.group(1)) if m else 99

        for platform in ('FE', 'TS'):
            items = suggestions.get(platform, [])
            # Orden estable: primero por prefijo numérico, luego mantiene orden relativo original
            items_sorted = sorted(list(enumerate(items)), key=lambda t: (_prio(t[1]), t[0]))
            # Quitar duplicados manteniendo el orden ya ordenado
            seen = set()
            cleaned = []
            for _, p in items_sorted:
                key = p.lower()
                if key in seen:
                    continue
                seen.add(key)
                cleaned.append(p)
            suggestions[platform] = cleaned

        
        return suggestions

    def calculate_stats(self, fe_path: str, ts_path: str) -> Dict[str, Any]:
        """Calcula estadísticas"""
        stats = {
            'FE': self._get_collection_stats(fe_path),
            'TS': self._get_collection_stats(ts_path),
            'comparison': {}
        }
        stats['comparison'] = {
            'difference': stats['FE']['total_files'] - stats['TS']['total_files']
        }
        return stats
    
    def _get_collection_stats(self, path: str) -> Dict[str, Any]:
        """Obtiene estadísticas de colección"""
        if not os.path.exists(path):
            return {'total_files': 0, 'by_type': {}, 'by_decade': {}}
        
        stats = {
            'total_files': 0,
            'by_type': defaultdict(int),
            'by_decade': defaultdict(int)
        }
        
        for root, dirs, files in os.walk(path):
            stats['total_files'] += len(files)
            for file in files:
                ext = os.path.splitext(file)[1].lower()
                if ext in self.VALID_EXTENSIONS:
                    file_type = self.FILE_TYPES.get(ext, 'OTROS')
                    stats['by_type'][file_type] += 1
        
        stats['by_type'] = dict(stats['by_type'])
        stats['by_decade'] = dict(stats['by_decade'])
        
        return stats