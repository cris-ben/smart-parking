"""
Smart Parking Management System
--------------------------------
A simple menu-driven parking lot manager for a college mini project.

- The parking lot starts empty. It has 10 car spaces and a separate
  area of 5 bike spaces, so bikes never take up a car space.
- Cars pay Rs. 20 (₹20) per hour and bikes pay Rs. 10 (₹10) per hour.
- Every parked vehicle is tracked by its vehicle number and type, and
  is given a fixed space (C1-C10 for cars, B1-B5 for bikes).
- A parking lot map shows every space and which vehicle is in it.
- The real entry and exit times are recorded automatically.
- Any part of an hour is charged as a full hour (minimum 1 hour).
- Parked vehicles are remembered in parked_vehicles.csv, so they are
  still there when the program is started again.
- Every completed stay is saved in parking_history.csv.
- Daily and monthly earnings reports show the money collected.
- You can search any vehicle number to see if it is parked now and
  all its past visits.
- A printable receipt is shown on exit and saved in the receipts folder.
- Records and earnings reports are protected by an admin password.
  The password is created the first time an admin option is used and
  is stored only as a salted hash in admin_password.txt.

Run it with:
    python parking.py
"""

import csv
import getpass
import hashlib
import hmac
import math
import os
from datetime import datetime

# Number of spaces for each vehicle type
SPACES = {
    "Car": 10,
    "Bike": 5,
}
TOTAL_SPACES = SPACES["Car"] + SPACES["Bike"]

# Hourly rate for each vehicle type
RATES = {
    "Car": 20,
    "Bike": 10,
}

# Space labels start with C for cars and B for bikes (C1, C2 ... B1, B2 ...)
SPACE_PREFIX = {
    "Car": "C",
    "Bike": "B",
}
MAP_SPACES_PER_ROW = 5
MAP_CELL_WIDTH = 10  # Long enough for the longest vehicle number

PARKED_FILE = "parked_vehicles.csv"
PARKED_HEADER = ["Vehicle Number", "Vehicle Type", "Entry Time", "Space"]

HISTORY_FILE = "parking_history.csv"
HISTORY_HEADER = ["Vehicle Number", "Vehicle Type", "Entry Time",
                  "Exit Time", "Hours", "Fee (Rs)"]

RECEIPTS_FOLDER = "receipts"
RECEIPT_WIDTH = 40

ADMIN_FILE = "admin_password.txt"
MIN_PASSWORD_LENGTH = 6
MAX_LOGIN_ATTEMPTS = 3
HASH_ROUNDS = 200000

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
DATE_FORMAT = "%Y-%m-%d"
MONTH_FORMAT = "%Y-%m"

# Remembers whether the admin has logged in during this run
session = {"admin_logged_in": False}


# ---------------------------------------------------------------
# Helper functions for times
# ---------------------------------------------------------------

def time_to_text(moment):
    """Turn a datetime into text like 2026-12-10 14:30:05."""
    return moment.strftime(TIME_FORMAT)


def text_to_time(text):
    """Turn text like 2026-12-10 14:30:05 back into a datetime."""
    return datetime.strptime(text, TIME_FORMAT)


def billable_hours(entry_time, exit_time):
    """
    Work out how many hours to charge.
    Any part of an hour counts as a full hour, and the minimum is 1 hour.
    Example: 2 hours 10 minutes -> 3 hours.
    """
    seconds_parked = (exit_time - entry_time).total_seconds()
    hours = math.ceil(seconds_parked / 3600)
    if hours < 1:
        hours = 1
    return hours


def duration_text(entry_time, exit_time):
    """Show the real time parked, e.g. '2 hr 10 min'."""
    total_minutes = int((exit_time - entry_time).total_seconds() // 60)
    hours = total_minutes // 60
    minutes = total_minutes % 60
    return str(hours) + " hr " + str(minutes) + " min"


# ---------------------------------------------------------------
# Admin password
# ---------------------------------------------------------------

def hash_password(password, salt):
    """Turn a password into a hash so the real password is never saved."""
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                               salt, HASH_ROUNDS).hex()


def create_admin_password():
    """Ask for a new admin password and save its salted hash. Returns True on success."""
    print("No admin password is set yet. Please create one.")
    password = getpass.getpass("New admin password (min 6 characters): ")
    if len(password) < MIN_PASSWORD_LENGTH:
        print("Error: Password must be at least", MIN_PASSWORD_LENGTH, "characters.")
        return False

    confirm = getpass.getpass("Confirm admin password: ")
    if password != confirm:
        print("Error: Passwords do not match.")
        return False

    salt = os.urandom(16)
    try:
        with open(ADMIN_FILE, "w", encoding="utf-8") as file:
            file.write(salt.hex() + "\n" + hash_password(password, salt) + "\n")
    except OSError:
        print("Error: Could not save the admin password.")
        return False

    print("Admin password created.")
    return True


def load_admin_password():
    """Read the saved salt and hash. Returns (salt, hash) or None if missing/broken."""
    if not os.path.exists(ADMIN_FILE):
        return None
    try:
        with open(ADMIN_FILE, "r", encoding="utf-8") as file:
            lines = file.read().split()
        return bytes.fromhex(lines[0]), lines[1]
    except (OSError, ValueError, IndexError):
        return None


def require_admin():
    """
    Make sure the admin is logged in before showing protected options.
    Returns True if access is allowed, otherwise False.
    """
    if session["admin_logged_in"]:
        return True

    saved = load_admin_password()
    if saved is None:
        if os.path.exists(ADMIN_FILE):
            # Never replace a damaged password file silently
            print("Error: The admin password file is damaged. Access denied.")
            return False
        if not create_admin_password():
            return False
        session["admin_logged_in"] = True
        return True

    salt, saved_hash = saved
    for attempt in range(1, MAX_LOGIN_ATTEMPTS + 1):
        password = getpass.getpass("Admin password: ")
        if hmac.compare_digest(hash_password(password, salt), saved_hash):
            session["admin_logged_in"] = True
            print("Admin login successful.")
            return True
        print("Wrong password. Attempts left:", MAX_LOGIN_ATTEMPTS - attempt)

    print("Access denied.")
    return False


def admin_logout():
    """Log the admin out so the password is needed again."""
    if session["admin_logged_in"]:
        session["admin_logged_in"] = False
        print("Admin logged out.")
    else:
        print("Admin is not logged in.")


# ---------------------------------------------------------------
# Counting spaces
# ---------------------------------------------------------------

def count_type(parked_vehicles, vehicle_type):
    """Count how many parked vehicles are of one type (Car or Bike)."""
    count = 0
    for info in parked_vehicles.values():
        if info["type"] == vehicle_type:
            count = count + 1
    return count


def vacant_spaces(parked_vehicles, vehicle_type):
    """How many free spaces are left for one vehicle type."""
    return SPACES[vehicle_type] - count_type(parked_vehicles, vehicle_type)


def space_label(vehicle_type, space):
    """Turn a type and space number into a label, e.g. ("Car", 3) -> "C3"."""
    return SPACE_PREFIX[vehicle_type] + str(space)


def vehicle_in_space(parked_vehicles, vehicle_type, space):
    """Return the vehicle number parked in a space, or None if it is free."""
    for number, info in parked_vehicles.items():
        if info["type"] == vehicle_type and info["space"] == space:
            return number
    return None


def first_free_space(parked_vehicles, vehicle_type):
    """Return the lowest free space number for a type, or None if all are taken."""
    for space in range(1, SPACES[vehicle_type] + 1):
        if vehicle_in_space(parked_vehicles, vehicle_type, space) is None:
            return space
    return None


# ---------------------------------------------------------------
# Saving and loading files
# ---------------------------------------------------------------

def load_parked_vehicles():
    """
    Read the vehicles that are still parked from parked_vehicles.csv.
    Returns a dictionary:
        {vehicle number: {"type": ..., "entry": datetime, "space": number}}.
    """
    parked_vehicles = {}
    if not os.path.exists(PARKED_FILE):
        return parked_vehicles  # First run: the parking lot starts empty

    try:
        with open(PARKED_FILE, "r", newline="", encoding="utf-8") as file:
            rows = list(csv.reader(file))
    except OSError:
        print("Warning: Could not read", PARKED_FILE)
        return parked_vehicles

    for row in rows[1:]:  # Skip the header row
        space_text = ""
        if len(row) == 2:
            # Older files had no vehicle type, so treat them as cars
            number, entry_text = row
            vehicle_type = "Car"
        elif len(row) == 3:
            # Older files had no space number; one is given below
            number, vehicle_type, entry_text = row
        elif len(row) == 4:
            number, vehicle_type, entry_text, space_text = row
        else:
            continue  # Ignore broken lines

        if vehicle_type not in RATES:
            continue
        try:
            entry_time = text_to_time(entry_text)
        except ValueError:
            continue  # Ignore lines with a bad time

        if count_type(parked_vehicles, vehicle_type) >= SPACES[vehicle_type]:
            continue  # Never load more vehicles than there are spaces

        # Keep the saved space if it is valid and still free,
        # otherwise move the vehicle to the first free space
        space = None
        if space_text.isdigit():
            space = int(space_text)
            if space < 1 or space > SPACES[vehicle_type]:
                space = None
            elif vehicle_in_space(parked_vehicles, vehicle_type, space) is not None:
                space = None
        if space is None:
            space = first_free_space(parked_vehicles, vehicle_type)

        parked_vehicles[number] = {"type": vehicle_type, "entry": entry_time,
                                   "space": space}

    return parked_vehicles


def save_parked_vehicles(parked_vehicles):
    """Write all currently parked vehicles to parked_vehicles.csv."""
    try:
        with open(PARKED_FILE, "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(PARKED_HEADER)
            for number, info in parked_vehicles.items():
                writer.writerow([number, info["type"], time_to_text(info["entry"]),
                                 info["space"]])
    except OSError:
        print("Warning: Could not save", PARKED_FILE)


def load_history():
    """
    Read every completed stay from parking_history.csv.
    Each row is: [number, type, entry, exit, hours, fee].
    """
    if not os.path.exists(HISTORY_FILE):
        return []

    try:
        with open(HISTORY_FILE, "r", newline="", encoding="utf-8") as file:
            rows = list(csv.reader(file))
    except OSError:
        print("Warning: Could not read", HISTORY_FILE)
        return []

    history = []
    for row in rows[1:]:  # Skip the header
        if len(row) == 5:
            # Older records had no vehicle type, so treat them as cars
            history.append([row[0], "Car"] + row[1:])
        elif len(row) == 6:
            history.append(row)
    return history


def upgrade_history_file():
    """Rewrite an old history file (without vehicle types) in the new format."""
    if not os.path.exists(HISTORY_FILE):
        return
    try:
        with open(HISTORY_FILE, "r", newline="", encoding="utf-8") as file:
            header = next(csv.reader(file), [])
    except OSError:
        return
    if header == HISTORY_HEADER:
        return  # Already in the new format

    history = load_history()
    try:
        with open(HISTORY_FILE, "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(HISTORY_HEADER)
            writer.writerows(history)
    except OSError:
        print("Warning: Could not upgrade", HISTORY_FILE)


def save_history(number, vehicle_type, entry_time, exit_time, hours, fee):
    """Add one completed stay to parking_history.csv."""
    file_is_new = not os.path.exists(HISTORY_FILE)
    try:
        with open(HISTORY_FILE, "a", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            if file_is_new:
                writer.writerow(HISTORY_HEADER)
            writer.writerow([number, vehicle_type, time_to_text(entry_time),
                             time_to_text(exit_time), hours, fee])
    except OSError:
        print("Warning: Could not save the record to", HISTORY_FILE)


# ---------------------------------------------------------------
# Receipts
# ---------------------------------------------------------------

def next_receipt_number():
    """Receipt numbers go R0001, R0002, ... based on how many stays are saved."""
    count = len(load_history()) + 1
    return "R" + str(count).zfill(4)


def build_receipt(receipt_no, number, vehicle_type, entry_time, exit_time, hours, fee):
    """Make the receipt text, ready to print on screen or save to a file."""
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


def save_receipt(receipt_no, receipt_text):
    """Save the receipt as a text file you can open and print. Returns its path."""
    try:
        os.makedirs(RECEIPTS_FOLDER, exist_ok=True)
        path = os.path.join(RECEIPTS_FOLDER, "receipt_" + receipt_no + ".txt")
        with open(path, "w", encoding="utf-8") as file:
            file.write(receipt_text + "\n")
        return path
    except OSError:
        print("Warning: Could not save the receipt file.")
        return None


# ---------------------------------------------------------------
# Menu actions
# ---------------------------------------------------------------

def show_menu():
    """Print the main menu."""
    print()
    print("===== Smart Parking Management System =====")
    print("Rates: Car ₹" + str(RATES["Car"]) + "/hr, Bike ₹" + str(RATES["Bike"]) + "/hr")
    print("1. Vehicle Entry")
    print("2. Vehicle Exit")
    print("3. Check Availability")
    print("4. Exit System")
    print("5. View Parking Records    (admin)")
    print("6. Daily Earnings Report   (admin)")
    print("7. Monthly Earnings Report (admin)")
    print("8. Search Vehicle")
    print("9. Admin Logout")
    print("10. Show Parking Lot Map")


def read_vehicle_number():
    """
    Ask for a vehicle number and clean it up.
    Spaces and hyphens are removed and letters are made uppercase,
    so "mh 12-ab 1234" becomes "MH12AB1234".
    Returns the cleaned number, or None if it is invalid.
    """
    text = input("Enter vehicle number (e.g. MH12AB1234): ")
    number = text.replace(" ", "").replace("-", "").upper()

    # A vehicle number should only have letters and digits, 4 to 10 characters
    if not number.isalnum() or len(number) < 4 or len(number) > 10:
        print("Error: Vehicle number must be 4-10 letters/digits.")
        return None

    return number


def read_vehicle_type():
    """Ask whether the vehicle is a car or a bike. Returns "Car", "Bike" or None."""
    print("Vehicle type: 1. Car (₹" + str(RATES["Car"]) + "/hr)  "
          "2. Bike (₹" + str(RATES["Bike"]) + "/hr)")
    choice = input("Enter vehicle type (1-2): ").strip()
    if choice == "1":
        return "Car"
    if choice == "2":
        return "Bike"
    print("Error: Please enter 1 for Car or 2 for Bike.")
    return None


def vehicle_entry(parked_vehicles):
    """Park one vehicle and record its type and real entry time."""
    if len(parked_vehicles) >= TOTAL_SPACES:
        print("Parking full.")
        return

    number = read_vehicle_number()
    if number is None:
        return  # Nothing changes when the input is invalid

    if number in parked_vehicles:
        print("Error: Vehicle", number, "is already parked.")
        return

    vehicle_type = read_vehicle_type()
    if vehicle_type is None:
        return

    if vacant_spaces(parked_vehicles, vehicle_type) == 0:
        print("Parking full for " + vehicle_type.lower() + "s.")
        return

    entry_time = datetime.now()
    space = first_free_space(parked_vehicles, vehicle_type)
    parked_vehicles[number] = {"type": vehicle_type, "entry": entry_time,
                               "space": space}
    save_parked_vehicles(parked_vehicles)

    print(vehicle_type, number, "parked successfully.")
    print("Please park in space:", space_label(vehicle_type, space))
    print("Entry time:", time_to_text(entry_time))
    print("Vacant " + vehicle_type.lower() + " spaces left:",
          vacant_spaces(parked_vehicles, vehicle_type))


def vehicle_exit(parked_vehicles):
    """Remove one vehicle, record its real exit time and charge the fee."""
    if len(parked_vehicles) == 0:
        print("No vehicles parked.")
        return

    number = read_vehicle_number()
    if number is None:
        return

    if number not in parked_vehicles:
        print("Error: Vehicle", number, "is not parked here.")
        return

    vehicle_type = parked_vehicles[number]["type"]
    entry_time = parked_vehicles[number]["entry"]
    space = parked_vehicles[number]["space"]
    exit_time = datetime.now()
    hours = billable_hours(entry_time, exit_time)
    fee = hours * RATES[vehicle_type]

    receipt_no = next_receipt_number()

    del parked_vehicles[number]
    save_parked_vehicles(parked_vehicles)
    save_history(number, vehicle_type, entry_time, exit_time, hours, fee)

    receipt_text = build_receipt(receipt_no, number, vehicle_type,
                                 entry_time, exit_time, hours, fee)
    print()
    print(receipt_text)
    path = save_receipt(receipt_no, receipt_text)
    if path is not None:
        print("Receipt saved to", path, "(open this file to print it)")
    print("Vehicle exited successfully. Space", space_label(vehicle_type, space),
          "is now free.")


def check_availability(parked_vehicles):
    """Show vacant and occupied spaces, plus each parked vehicle's details."""
    occupied = len(parked_vehicles)

    for vehicle_type in SPACES:
        print(vehicle_type + " spaces -> Vacant:", vacant_spaces(parked_vehicles, vehicle_type),
              "| Occupied:", count_type(parked_vehicles, vehicle_type),
              "| Total:", SPACES[vehicle_type])
    print("All spaces -> Vacant:", TOTAL_SPACES - occupied, "| Occupied:", occupied)

    if occupied > 0:
        print("Parked vehicles:")
        position = 1
        for number, info in parked_vehicles.items():
            print("  " + str(position) + ". " + number + " [" + info["type"] + "]"
                  " in space " + space_label(info["type"], info["space"]) +
                  " (entered " + time_to_text(info["entry"]) + ")")
            position = position + 1


def print_map_row(parked_vehicles, vehicle_type, first_space, last_space):
    """Draw one row of spaces as boxes: the label on top, the vehicle below."""
    border = "+"
    labels = "|"
    contents = "|"
    for space in range(first_space, last_space + 1):
        number = vehicle_in_space(parked_vehicles, vehicle_type, space)
        if number is None:
            number = "- free -"
        border = border + "-" * (MAP_CELL_WIDTH + 2) + "+"
        labels = labels + " " + space_label(vehicle_type, space).ljust(MAP_CELL_WIDTH) + " |"
        contents = contents + " " + number.center(MAP_CELL_WIDTH) + " |"
    print(border)
    print(labels)
    print(contents)
    print(border)


def show_parking_map(parked_vehicles):
    """Draw the whole parking lot, showing which spaces are taken and by whom."""
    print()
    print("=============== PARKING LOT MAP ===============")
    print("                   ENTRANCE")
    for vehicle_type in SPACES:
        print()
        print(vehicle_type.upper() + " AREA  (" +
              str(vacant_spaces(parked_vehicles, vehicle_type)) + " of " +
              str(SPACES[vehicle_type]) + " free)")
        first_space = 1
        while first_space <= SPACES[vehicle_type]:
            last_space = min(first_space + MAP_SPACES_PER_ROW - 1, SPACES[vehicle_type])
            print_map_row(parked_vehicles, vehicle_type, first_space, last_space)
            first_space = last_space + 1
    print()
    print("Total: " + str(TOTAL_SPACES - len(parked_vehicles)) + " free, " +
          str(len(parked_vehicles)) + " occupied")


def print_history_row(row):
    """Print one completed stay on a single line."""
    number, vehicle_type, entry_text, exit_text, hours, fee = row
    print(number, "[" + vehicle_type + "] | In:", entry_text, "| Out:", exit_text,
          "|", hours, "hour(s) | ₹" + fee)


def view_records():
    """Print every completed stay from the history file."""
    history = load_history()
    if len(history) == 0:
        print("No parking records found yet.")
        return

    print("----- Parking Records -----")
    total_collected = 0
    for row in history:
        print_history_row(row)
        total_collected = total_collected + int(row[5])
    print("Total records:", len(history))
    print("Total fees collected: ₹" + str(total_collected))


def print_type_totals(type_totals):
    """Print earnings split by vehicle type, e.g. Car: 3 vehicle(s), ₹180."""
    for vehicle_type in RATES:
        count, earnings = type_totals[vehicle_type]
        print("  " + vehicle_type + ":", count, "vehicle(s), ₹" + str(earnings))


def daily_earnings_report():
    """Show how many vehicles left and how much was earned on one date."""
    today = datetime.now().strftime(DATE_FORMAT)
    text = input("Enter date (YYYY-MM-DD) or press Enter for today: ").strip()

    if text == "":
        report_date = today
    else:
        try:
            report_date = datetime.strptime(text, DATE_FORMAT).strftime(DATE_FORMAT)
        except ValueError:
            print("Error: Date must look like 2026-12-10.")
            return

    vehicles_count = 0
    total_hours = 0
    total_earnings = 0
    type_totals = {"Car": [0, 0], "Bike": [0, 0]}  # [vehicles, earnings]

    print("----- Daily Earnings Report for", report_date, "-----")
    for row in load_history():
        vehicle_type, exit_text, hours, fee = row[1], row[3], row[4], row[5]
        # A stay is counted on the day the vehicle exits (when it pays)
        if exit_text.startswith(report_date):
            print_history_row(row)
            vehicles_count = vehicles_count + 1
            total_hours = total_hours + int(hours)
            total_earnings = total_earnings + int(fee)
            type_totals[vehicle_type][0] = type_totals[vehicle_type][0] + 1
            type_totals[vehicle_type][1] = type_totals[vehicle_type][1] + int(fee)

    if vehicles_count == 0:
        print("No vehicles exited on this date.")
    print("Vehicles served:", vehicles_count)
    print("Hours charged:", total_hours)
    print_type_totals(type_totals)
    print("Total earnings: ₹" + str(total_earnings))


def monthly_earnings_report():
    """Show day-by-day earnings and the total for one month."""
    this_month = datetime.now().strftime(MONTH_FORMAT)
    text = input("Enter month (YYYY-MM) or press Enter for this month: ").strip()

    if text == "":
        report_month = this_month
    else:
        try:
            report_month = datetime.strptime(text, MONTH_FORMAT).strftime(MONTH_FORMAT)
        except ValueError:
            print("Error: Month must look like 2026-12.")
            return

    # daily_totals looks like {"2026-12-10": [vehicles, hours, earnings]}
    daily_totals = {}
    type_totals = {"Car": [0, 0], "Bike": [0, 0]}  # [vehicles, earnings]
    for row in load_history():
        vehicle_type, exit_text, hours, fee = row[1], row[3], row[4], row[5]
        if exit_text.startswith(report_month):
            day = exit_text[:10]  # The "YYYY-MM-DD" part
            if day not in daily_totals:
                daily_totals[day] = [0, 0, 0]
            daily_totals[day][0] = daily_totals[day][0] + 1
            daily_totals[day][1] = daily_totals[day][1] + int(hours)
            daily_totals[day][2] = daily_totals[day][2] + int(fee)
            type_totals[vehicle_type][0] = type_totals[vehicle_type][0] + 1
            type_totals[vehicle_type][1] = type_totals[vehicle_type][1] + int(fee)

    print("----- Monthly Earnings Report for", report_month, "-----")
    if len(daily_totals) == 0:
        print("No vehicles exited in this month.")
        return

    total_vehicles = 0
    total_hours = 0
    total_earnings = 0
    print("Date        | Vehicles | Hours | Earnings")
    for day in sorted(daily_totals):
        vehicles, hours, earnings = daily_totals[day]
        print(day, "|", str(vehicles).rjust(8), "|", str(hours).rjust(5),
              "| ₹" + str(earnings))
        total_vehicles = total_vehicles + vehicles
        total_hours = total_hours + hours
        total_earnings = total_earnings + earnings

    print("Days with earnings:", len(daily_totals))
    print("Vehicles served:", total_vehicles)
    print("Hours charged:", total_hours)
    print_type_totals(type_totals)
    print("Total earnings: ₹" + str(total_earnings))


def search_vehicle(parked_vehicles):
    """Show whether a vehicle is parked now and list all its past visits."""
    number = read_vehicle_number()
    if number is None:
        return

    print("----- Search Result for", number, "-----")
    if number in parked_vehicles:
        vehicle_type = parked_vehicles[number]["type"]
        entry_time = parked_vehicles[number]["entry"]
        now = datetime.now()
        hours_so_far = billable_hours(entry_time, now)
        print("Status: PARKED NOW")
        print("Vehicle type:", vehicle_type)
        print("Space:", space_label(vehicle_type, parked_vehicles[number]["space"]))
        print("Entry time:", time_to_text(entry_time))
        print("Parked for:", duration_text(entry_time, now))
        print("Fee if it exits now: ₹" + str(hours_so_far * RATES[vehicle_type]))
    else:
        print("Status: Not parked right now")

    visits = 0
    total_paid = 0
    for row in load_history():
        if row[0] == number:
            if visits == 0:
                print("Past visits:")
            visits = visits + 1
            print("  " + str(visits) + ".", end=" ")
            print_history_row(row)
            total_paid = total_paid + int(row[5])

    if visits == 0:
        print("No past visits found.")
    else:
        print("Total visits:", visits)
        print("Total paid: ₹" + str(total_paid))


def main():
    upgrade_history_file()
    parked_vehicles = load_parked_vehicles()
    if len(parked_vehicles) > 0:
        print("Loaded", len(parked_vehicles), "parked vehicle(s) from", PARKED_FILE)

    while True:
        show_menu()
        choice = input("Enter your choice (1-10): ").strip()

        if choice == "1":
            vehicle_entry(parked_vehicles)
        elif choice == "2":
            vehicle_exit(parked_vehicles)
        elif choice == "3":
            check_availability(parked_vehicles)
        elif choice == "4":
            print("Thank you for using the Smart Parking Management System. Goodbye!")
            break
        elif choice == "5":
            if require_admin():
                view_records()
        elif choice == "6":
            if require_admin():
                daily_earnings_report()
        elif choice == "7":
            if require_admin():
                monthly_earnings_report()
        elif choice == "8":
            search_vehicle(parked_vehicles)
        elif choice == "9":
            admin_logout()
        elif choice == "10":
            show_parking_map(parked_vehicles)
        else:
            print("Invalid choice. Please enter a number from 1 to 10.")


if __name__ == "__main__":
    main()
