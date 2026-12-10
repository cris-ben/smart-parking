"""
Core business logic and persistence for the Smart Parking Management System.

Preserves full file-format compatibility with the CLI version:
- parked_vehicles.csv
- parking_history.csv
- admin_password.txt
- receipts/receipt_R0001.txt ...
"""

import csv
import hashlib
import hmac
import math
import os
import threading
from datetime import datetime

SPACES = {
    "Car": 10,
    "Bike": 5,
}
TOTAL_SPACES = SPACES["Car"] + SPACES["Bike"]

RATES = {
    "Car": 20,
    "Bike": 10,
}

SPACE_PREFIX = {
    "Car": "C",
    "Bike": "B",
}

PARKED_FILE = "parked_vehicles.csv"
PARKED_HEADER = ["Vehicle Number", "Vehicle Type", "Entry Time", "Space"]

HISTORY_FILE = "parking_history.csv"
HISTORY_HEADER = [
    "Vehicle Number",
    "Vehicle Type",
    "Entry Time",
    "Exit Time",
    "Hours",
    "Fee (Rs)",
]

RECEIPTS_FOLDER = "receipts"
RECEIPT_WIDTH = 40

ADMIN_FILE = "admin_password.txt"
MIN_PASSWORD_LENGTH = 6
MAX_LOGIN_ATTEMPTS = 3
HASH_ROUNDS = 200000

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
DATE_FORMAT = "%Y-%m-%d"
MONTH_FORMAT = "%Y-%m"


class ParkingError(Exception):
    """Domain validation or state error with an HTTP-friendly status code."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def time_to_text(moment):
    """Turn a datetime into text like 2026-12-10 14:30:05."""
    return moment.strftime(TIME_FORMAT)


def text_to_time(text):
    """Turn text like 2026-12-10 14:30:05 back into a datetime."""
    return datetime.strptime(text, TIME_FORMAT)


def billable_hours(entry_time, exit_time):
    """Calculate billable hours (ceil, minimum 1 hour)."""
    seconds_parked = max(0.0, (exit_time - entry_time).total_seconds())
    hours = math.ceil(seconds_parked / 3600)
    return max(1, hours)


def duration_text(entry_time, exit_time):
    """Format elapsed parking duration like '2 hr 10 min'."""
    total_minutes = max(0, int((exit_time - entry_time).total_seconds() // 60))
    hours = total_minutes // 60
    minutes = total_minutes % 60
    return f"{hours} hr {minutes} min"


def normalize_vehicle_number(text):
    """Clean and validate a vehicle number (4-10 alphanumeric characters)."""
    if not isinstance(text, str):
        raise ParkingError("Vehicle number is required.")
    number = text.replace(" ", "").replace("-", "").upper()
    if not number.isalnum() or len(number) < 4 or len(number) > 10:
        raise ParkingError("Vehicle number must be 4-10 letters/digits.")
    return number


def space_label(vehicle_type, space):
    """Format a space label such as C3 or B1."""
    return SPACE_PREFIX[vehicle_type] + str(space)


def hash_password(password, salt):
    """Hash a password with PBKDF2-HMAC-SHA256."""
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, HASH_ROUNDS
    ).hex()


class ParkingManager:
    """Thread-safe manager for parking lot state, history, receipts, and admin auth."""

    def __init__(self, base_dir=None):
        self.base_dir = os.path.abspath(base_dir or os.getcwd())
        self.parked_file = os.path.join(self.base_dir, PARKED_FILE)
        self.history_file = os.path.join(self.base_dir, HISTORY_FILE)
        self.receipts_folder = os.path.join(self.base_dir, RECEIPTS_FOLDER)
        self.admin_file = os.path.join(self.base_dir, ADMIN_FILE)
        self._lock = threading.RLock()
        self.upgrade_history_file()
        self.parked_vehicles = self.load_parked_vehicles()

    # ---------------------------------------------------------------
    # Space helpers
    # ---------------------------------------------------------------

    def _count_type(self, parked, vehicle_type):
        return sum(1 for info in parked.values() if info["type"] == vehicle_type)

    def _vacant_spaces(self, parked, vehicle_type):
        return SPACES[vehicle_type] - self._count_type(parked, vehicle_type)

    def _vehicle_in_space(self, parked, vehicle_type, space):
        for number, info in parked.items():
            if info["type"] == vehicle_type and info["space"] == space:
                return number
        return None

    def _first_free_space(self, parked, vehicle_type):
        for space in range(1, SPACES[vehicle_type] + 1):
            if self._vehicle_in_space(parked, vehicle_type, space) is None:
                return space
        return None

    # ---------------------------------------------------------------
    # Persistence
    # ---------------------------------------------------------------

    def load_parked_vehicles(self):
        """Load currently parked vehicles from parked_vehicles.csv."""
        parked = {}
        if not os.path.exists(self.parked_file):
            return parked

        try:
            with open(self.parked_file, "r", newline="", encoding="utf-8") as file:
                rows = list(csv.reader(file))
        except OSError:
            return parked

        for row in rows[1:]:
            space_text = ""
            if len(row) == 2:
                number, entry_text = row
                vehicle_type = "Car"
            elif len(row) == 3:
                number, vehicle_type, entry_text = row
            elif len(row) == 4:
                number, vehicle_type, entry_text, space_text = row
            else:
                continue

            if vehicle_type not in RATES:
                continue
            try:
                entry_time = text_to_time(entry_text)
            except ValueError:
                continue

            if self._count_type(parked, vehicle_type) >= SPACES[vehicle_type]:
                continue

            space = None
            if space_text.isdigit():
                candidate = int(space_text)
                if 1 <= candidate <= SPACES[vehicle_type]:
                    if self._vehicle_in_space(parked, vehicle_type, candidate) is None:
                        space = candidate
            if space is None:
                space = self._first_free_space(parked, vehicle_type)

            parked[number] = {
                "type": vehicle_type,
                "entry": entry_time,
                "space": space,
            }

        return parked

    def _save_parked_vehicles(self):
        with open(self.parked_file, "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(PARKED_HEADER)
            for number, info in self.parked_vehicles.items():
                writer.writerow([
                    number,
                    info["type"],
                    time_to_text(info["entry"]),
                    info["space"],
                ])

    def load_history(self):
        """Read all completed stays from parking_history.csv."""
        if not os.path.exists(self.history_file):
            return []

        try:
            with open(self.history_file, "r", newline="", encoding="utf-8") as file:
                rows = list(csv.reader(file))
        except OSError:
            return []

        history = []
        for row in rows[1:]:
            if len(row) == 5:
                history.append([row[0], "Car"] + row[1:])
            elif len(row) == 6:
                history.append(row)
        return history

    def upgrade_history_file(self):
        """Upgrade legacy 5-column history files to the 6-column format."""
        if not os.path.exists(self.history_file):
            return
        try:
            with open(self.history_file, "r", newline="", encoding="utf-8") as file:
                header = next(csv.reader(file), [])
        except OSError:
            return
        if header == HISTORY_HEADER:
            return

        history = self.load_history()
        try:
            with open(self.history_file, "w", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                writer.writerow(HISTORY_HEADER)
                writer.writerows(history)
        except OSError:
            pass

    def _save_history(self, number, vehicle_type, entry_time, exit_time, hours, fee):
        file_is_new = not os.path.exists(self.history_file)
        with open(self.history_file, "a", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            if file_is_new:
                writer.writerow(HISTORY_HEADER)
            writer.writerow([
                number,
                vehicle_type,
                time_to_text(entry_time),
                time_to_text(exit_time),
                hours,
                fee,
            ])

    # ---------------------------------------------------------------
    # Receipts
    # ---------------------------------------------------------------

    def _next_receipt_number(self):
        count = len(self.load_history()) + 1
        return "R" + str(count).zfill(4)

    def build_receipt(self, receipt_no, number, vehicle_type, entry_time, exit_time, hours, fee):
        line = "=" * RECEIPT_WIDTH
        dashes = "-" * RECEIPT_WIDTH
        lines = [
            line,
            "SMART PARKING MANAGEMENT SYSTEM".center(RECEIPT_WIDTH),
            "PARKING RECEIPT".center(RECEIPT_WIDTH),
            line,
            "Receipt No   : " + receipt_no,
            "Vehicle No   : " + number,
            "Vehicle Type : " + vehicle_type,
            dashes,
            "Entry Time   : " + time_to_text(entry_time),
            "Exit Time    : " + time_to_text(exit_time),
            "Time Parked  : " + duration_text(entry_time, exit_time),
            "Hours Charged: " + str(hours),
            "Rate         : ₹" + str(RATES[vehicle_type]) + " per hour",
            dashes,
            "TOTAL PAID   : ₹" + str(fee),
            line,
            "Thank you! Drive safely.".center(RECEIPT_WIDTH),
            line,
        ]
        return "\n".join(lines)

    def _save_receipt(self, receipt_no, receipt_text):
        os.makedirs(self.receipts_folder, exist_ok=True)
        filename = f"receipt_{receipt_no}.txt"
        path = os.path.join(self.receipts_folder, filename)
        with open(path, "w", encoding="utf-8") as file:
            file.write(receipt_text + "\n")
        return filename

    def get_receipt_text(self, receipt_no):
        """Return saved receipt text if found."""
        safe_no = "".join(ch for ch in str(receipt_no) if ch.isalnum())
        if not safe_no:
            raise ParkingError("Invalid receipt number.", 400)
        path = os.path.join(self.receipts_folder, f"receipt_{safe_no}.txt")
        if not os.path.exists(path):
            raise ParkingError("Receipt not found.", 404)
        with open(path, "r", encoding="utf-8") as file:
            return file.read()

    # ---------------------------------------------------------------
    # Admin authentication
    # ---------------------------------------------------------------

    def admin_password_state(self):
        """Return 'unconfigured', 'configured', or 'damaged'."""
        if not os.path.exists(self.admin_file):
            return "unconfigured"
        try:
            with open(self.admin_file, "r", encoding="utf-8") as file:
                lines = file.read().split()
            salt = bytes.fromhex(lines[0])
            saved_hash = lines[1]
            if not salt or not saved_hash:
                return "damaged"
            return "configured"
        except (OSError, ValueError, IndexError):
            return "damaged"

    def _load_admin_password(self):
        if not os.path.exists(self.admin_file):
            return None
        try:
            with open(self.admin_file, "r", encoding="utf-8") as file:
                lines = file.read().split()
            return bytes.fromhex(lines[0]), lines[1]
        except (OSError, ValueError, IndexError):
            return None

    def setup_admin_password(self, password, confirm):
        """Create the initial admin password when none exists yet."""
        with self._lock:
            state = self.admin_password_state()
            if state == "damaged":
                raise ParkingError(
                    "The admin password file is damaged. Access denied.", 403
                )
            if state == "configured":
                raise ParkingError("Admin password is already configured.", 409)

            if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
                raise ParkingError(
                    f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
                )
            if password != confirm:
                raise ParkingError("Passwords do not match.")

            salt = os.urandom(16)
            try:
                with open(self.admin_file, "w", encoding="utf-8") as file:
                    file.write(
                        salt.hex() + "\n" + hash_password(password, salt) + "\n"
                    )
            except OSError as exc:
                raise ParkingError("Could not save the admin password.", 500) from exc

    def verify_admin_password(self, password):
        """Verify an admin password against admin_password.txt."""
        with self._lock:
            state = self.admin_password_state()
            if state == "unconfigured":
                raise ParkingError("Admin password is not configured yet.", 400)
            if state == "damaged":
                raise ParkingError(
                    "The admin password file is damaged. Access denied.", 403
                )
            saved = self._load_admin_password()
            if saved is None:
                raise ParkingError("Could not read admin password.", 500)
            salt, saved_hash = saved
            return hmac.compare_digest(hash_password(str(password), salt), saved_hash)

    # ---------------------------------------------------------------
    # Public operations
    # ---------------------------------------------------------------

    def get_status(self, now=None):
        """Return availability counts, rates, parked list, and full lot map."""
        with self._lock:
            current_time = now or datetime.now()
            occupied = len(self.parked_vehicles)

            by_type = {}
            areas = {}
            for vehicle_type, total in SPACES.items():
                used = self._count_type(self.parked_vehicles, vehicle_type)
                by_type[vehicle_type] = {
                    "total": total,
                    "occupied": used,
                    "vacant": total - used,
                    "rate": RATES[vehicle_type],
                }
                slots = []
                for space in range(1, total + 1):
                    number = self._vehicle_in_space(
                        self.parked_vehicles, vehicle_type, space
                    )
                    slot_info = {
                        "space": space,
                        "label": space_label(vehicle_type, space),
                        "occupied": number is not None,
                        "vehicle_number": number,
                    }
                    if number is not None:
                        entry_time = self.parked_vehicles[number]["entry"]
                        hours = billable_hours(entry_time, current_time)
                        slot_info.update({
                            "entry_time": time_to_text(entry_time),
                            "duration": duration_text(entry_time, current_time),
                            "current_hours": hours,
                            "current_fee": hours * RATES[vehicle_type],
                        })
                    slots.append(slot_info)
                areas[vehicle_type] = slots

            parked_list = []
            for number, info in self.parked_vehicles.items():
                entry_time = info["entry"]
                vehicle_type = info["type"]
                hours = billable_hours(entry_time, current_time)
                parked_list.append({
                    "vehicle_number": number,
                    "vehicle_type": vehicle_type,
                    "space": info["space"],
                    "space_label": space_label(vehicle_type, info["space"]),
                    "entry_time": time_to_text(entry_time),
                    "duration": duration_text(entry_time, current_time),
                    "current_hours": hours,
                    "current_fee": hours * RATES[vehicle_type],
                })
            parked_list.sort(key=lambda item: (item["vehicle_type"], item["space"]))

            return {
                "total_spaces": TOTAL_SPACES,
                "occupied": occupied,
                "vacant": TOTAL_SPACES - occupied,
                "rates": dict(RATES),
                "by_type": by_type,
                "areas": areas,
                "parked_vehicles": parked_list,
                "server_time": time_to_text(current_time),
            }

    def vehicle_entry(self, raw_number, vehicle_type, now=None):
        """Park a vehicle in the first available space for its type."""
        with self._lock:
            if len(self.parked_vehicles) >= TOTAL_SPACES:
                raise ParkingError("Parking full.", 409)

            number = normalize_vehicle_number(raw_number)
            if number in self.parked_vehicles:
                raise ParkingError(f"Vehicle {number} is already parked.", 409)

            if vehicle_type not in RATES:
                raise ParkingError("Vehicle type must be Car or Bike.")

            if self._vacant_spaces(self.parked_vehicles, vehicle_type) == 0:
                raise ParkingError(
                    f"Parking full for {vehicle_type.lower()}s.", 409
                )

            entry_time = now or datetime.now()
            space = self._first_free_space(self.parked_vehicles, vehicle_type)
            self.parked_vehicles[number] = {
                "type": vehicle_type,
                "entry": entry_time,
                "space": space,
            }
            try:
                self._save_parked_vehicles()
            except OSError as exc:
                del self.parked_vehicles[number]
                raise ParkingError("Could not save parked vehicles.", 500) from exc

            return {
                "vehicle_number": number,
                "vehicle_type": vehicle_type,
                "space": space,
                "space_label": space_label(vehicle_type, space),
                "entry_time": time_to_text(entry_time),
                "vacant_left": self._vacant_spaces(self.parked_vehicles, vehicle_type),
            }

    def vehicle_exit(self, raw_number, now=None):
        """Exit a parked vehicle, calculate fee, save history & receipt."""
        with self._lock:
            if not self.parked_vehicles:
                raise ParkingError("No vehicles parked.", 400)

            number = normalize_vehicle_number(raw_number)
            if number not in self.parked_vehicles:
                raise ParkingError(f"Vehicle {number} is not parked here.", 404)

            info = self.parked_vehicles[number]
            vehicle_type = info["type"]
            entry_time = info["entry"]
            space = info["space"]
            exit_time = now or datetime.now()
            hours = billable_hours(entry_time, exit_time)
            fee = hours * RATES[vehicle_type]
            receipt_no = self._next_receipt_number()

            del self.parked_vehicles[number]
            self._save_parked_vehicles()
            self._save_history(number, vehicle_type, entry_time, exit_time, hours, fee)

            receipt_text = self.build_receipt(
                receipt_no, number, vehicle_type, entry_time, exit_time, hours, fee
            )
            receipt_filename = self._save_receipt(receipt_no, receipt_text)

            return {
                "receipt_no": receipt_no,
                "receipt_filename": receipt_filename,
                "receipt_text": receipt_text,
                "vehicle_number": number,
                "vehicle_type": vehicle_type,
                "space_label": space_label(vehicle_type, space),
                "entry_time": time_to_text(entry_time),
                "exit_time": time_to_text(exit_time),
                "duration": duration_text(entry_time, exit_time),
                "hours": hours,
                "rate": RATES[vehicle_type],
                "fee": fee,
            }

    def search_vehicle(self, raw_number, now=None):
        """Return current parking status (if any) and past visit history."""
        with self._lock:
            number = normalize_vehicle_number(raw_number)
            current_time = now or datetime.now()

            current = None
            if number in self.parked_vehicles:
                info = self.parked_vehicles[number]
                vehicle_type = info["type"]
                entry_time = info["entry"]
                hours_so_far = billable_hours(entry_time, current_time)
                current = {
                    "vehicle_number": number,
                    "vehicle_type": vehicle_type,
                    "space": info["space"],
                    "space_label": space_label(vehicle_type, info["space"]),
                    "entry_time": time_to_text(entry_time),
                    "duration": duration_text(entry_time, current_time),
                    "hours_so_far": hours_so_far,
                    "fee_now": hours_so_far * RATES[vehicle_type],
                }

            visits = []
            total_paid = 0
            for row in self.load_history():
                if row[0] == number:
                    fee = int(row[5])
                    visits.append({
                        "vehicle_number": row[0],
                        "vehicle_type": row[1],
                        "entry_time": row[2],
                        "exit_time": row[3],
                        "hours": int(row[4]),
                        "fee": fee,
                    })
                    total_paid += fee

            return {
                "vehicle_number": number,
                "parked_now": current is not None,
                "current": current,
                "visits": visits,
                "total_visits": len(visits),
                "total_paid": total_paid,
            }

    # ---------------------------------------------------------------
    # Admin reports
    # ---------------------------------------------------------------

    def get_records(self):
        """Return all completed stays and total collected fees."""
        with self._lock:
            records = []
            total_collected = 0
            for row in self.load_history():
                fee = int(row[5])
                records.append({
                    "vehicle_number": row[0],
                    "vehicle_type": row[1],
                    "entry_time": row[2],
                    "exit_time": row[3],
                    "hours": int(row[4]),
                    "fee": fee,
                })
                total_collected += fee

            return {
                "records": list(reversed(records)),
                "total_records": len(records),
                "total_collected": total_collected,
            }

    def get_daily_report(self, date_text=None):
        """Return earnings and stay breakdown for one YYYY-MM-DD date."""
        with self._lock:
            if not date_text:
                report_date = datetime.now().strftime(DATE_FORMAT)
            else:
                try:
                    report_date = datetime.strptime(
                        date_text.strip(), DATE_FORMAT
                    ).strftime(DATE_FORMAT)
                except ValueError as exc:
                    raise ParkingError("Date must look like 2026-12-10.") from exc

            records = []
            vehicles_count = 0
            total_hours = 0
            total_earnings = 0
            type_totals = {vtype: {"count": 0, "earnings": 0} for vtype in RATES}

            for row in self.load_history():
                vehicle_type, exit_text, hours_str, fee_str = (
                    row[1],
                    row[3],
                    row[4],
                    row[5],
                )
                if exit_text.startswith(report_date):
                    hours = int(hours_str)
                    fee = int(fee_str)
                    records.append({
                        "vehicle_number": row[0],
                        "vehicle_type": vehicle_type,
                        "entry_time": row[2],
                        "exit_time": exit_text,
                        "hours": hours,
                        "fee": fee,
                    })
                    vehicles_count += 1
                    total_hours += hours
                    total_earnings += fee
                    if vehicle_type in type_totals:
                        type_totals[vehicle_type]["count"] += 1
                        type_totals[vehicle_type]["earnings"] += fee

            return {
                "date": report_date,
                "records": records,
                "vehicles_served": vehicles_count,
                "hours_charged": total_hours,
                "by_type": type_totals,
                "total_earnings": total_earnings,
            }

    def get_monthly_report(self, month_text=None):
        """Return day-by-day earnings and totals for one YYYY-MM month."""
        with self._lock:
            if not month_text:
                report_month = datetime.now().strftime(MONTH_FORMAT)
            else:
                try:
                    report_month = datetime.strptime(
                        month_text.strip(), MONTH_FORMAT
                    ).strftime(MONTH_FORMAT)
                except ValueError as exc:
                    raise ParkingError("Month must look like 2026-12.") from exc

            daily_totals = {}
            type_totals = {vtype: {"count": 0, "earnings": 0} for vtype in RATES}

            for row in self.load_history():
                vehicle_type, exit_text, hours_str, fee_str = (
                    row[1],
                    row[3],
                    row[4],
                    row[5],
                )
                if exit_text.startswith(report_month):
                    day = exit_text[:10]
                    hours = int(hours_str)
                    fee = int(fee_str)
                    if day not in daily_totals:
                        daily_totals[day] = {
                            "date": day,
                            "vehicles": 0,
                            "hours": 0,
                            "earnings": 0,
                        }
                    daily_totals[day]["vehicles"] += 1
                    daily_totals[day]["hours"] += hours
                    daily_totals[day]["earnings"] += fee
                    if vehicle_type in type_totals:
                        type_totals[vehicle_type]["count"] += 1
                        type_totals[vehicle_type]["earnings"] += fee

            days = [daily_totals[day] for day in sorted(daily_totals)]
            total_vehicles = sum(d["vehicles"] for d in days)
            total_hours = sum(d["hours"] for d in days)
            total_earnings = sum(d["earnings"] for d in days)

            return {
                "month": report_month,
                "days": days,
                "days_with_earnings": len(days),
                "vehicles_served": total_vehicles,
                "hours_charged": total_hours,
                "by_type": type_totals,
                "total_earnings": total_earnings,
            }
