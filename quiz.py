#!/usr/bin/env python3
"""Quiz buzzer for up to 4 USB/Bluetooth gamepads on macOS.

Install: python3 -m pip install --upgrade pygame-ce
Run:     python3 quiz_gamepad_buzzer_python_tones.py

Controls:
  Gamepad button  Buzz in (ranked First, Second, Third, Fourth; First has a white outline)
  1 / 2 / 3 / 4   Add one Point (repeatable)
  Shift+1-4       Subtract one Point (negative totals allowed)
  First buzzer    Play that player's 200 ms note (C5, E5, G5, C6)
  T               Toggle controller test mode (no buzzes/scores in test mode)
  Space           Start a new question/round without awarding a win
  C               Clear win totals
  Escape          Quit

Important: Connection status and round status are separate. In test mode the app
reports all button presses, button releases, stick movements, and D-pad actions.
"""

import os
import sys
import time
import math
from array import array
from dataclasses import dataclass, field

# Set before importing pygame. Same setting as the diagnostic that worked.
os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"

try:
    import pygame
except ImportError:
    sys.exit("Pygame is missing. Install it using: python3 -m pip install --upgrade pygame-ce")

PLAYER_TONES = (523.25, 659.25, 783.99, 1046.50)  # C5 E5 G5 C6
TONE_SECONDS = 0.20

WIDTH, HEIGHT = 1000, 745
BG = (15, 22, 35)
PANEL = (26, 37, 56)
TEXT = (245, 248, 255)
MUTED = (158, 174, 196)
GREEN = (74, 222, 128)
YELLOW = (250, 204, 21)
BLUE = (91, 177, 255)
RED = (248, 113, 113)
COLORS = [(90, 164, 255), (242, 135, 105), (177, 139, 250), (77, 202, 183)]


@dataclass
class Player:
    number: int
    joystick: object = None
    instance_id: int = None
    device_name: str = "No controller assigned"
    held_buttons: set = field(default_factory=set)
    points: int = 0
    last_input: str = "Press a button in TEST mode"
    last_input_at: float = 0.0
    input_count: int = 0

    @property
    def connected(self):
        return self.joystick is not None


class BuzzerApp:
    def __init__(self):
        pygame.mixer.pre_init(44100, -16, 1, 512)
        pygame.init()
        pygame.joystick.init()
        self.screen = pygame.display.set_mode((WIDTH, HEIGHT))
        pygame.display.set_caption("Quiz Gamepad Buzzer - macOS")
        self.clock = pygame.time.Clock()
        self.title_font = pygame.font.SysFont("Arial", 37, bold=True)
        self.banner_font = pygame.font.SysFont("Arial", 30, bold=True)
        self.font = pygame.font.SysFont("Arial", 22)
        self.small_font = pygame.font.SysFont("Arial", 18)
        self.players = []  # One entry per connected controller, up to four.
        self.by_id = {}  # Instance ID -> player; instance IDs are not device indices.
        self.order = []  # (player number, button index, monotonic timestamp)
        self.round_number = 1
        self.test_mode = False
        self.last_scan_at = 0.0
        self.tone_sounds = self.make_tones()
        # Do the same explicit .init() as in the successfully tested diagnostic.
        self.scan_controllers()

    @staticmethod
    def make_tones():
        """Generate four short sine tones; no external WAV file required."""
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(44100, -16, 1, 512)
            rate, sample_format, channels = pygame.mixer.get_init()
            if sample_format != -16 or channels not in (1, 2):
                print("Audio mixer format unsupported; running silently.", flush=True)
                return []
            frames = round(rate * TONE_SECONDS)
            ramp = max(1, round(rate * 0.008))
            sounds = []
            for freq in PLAYER_TONES:
                samples = array('h')
                for i in range(frames):
                    envelope = min(1.0, i / ramp, (frames - 1 - i) / ramp)
                    value = round(32767 * 0.24 * max(0.0, envelope) * math.sin(2 * math.pi * freq * i / rate))
                    for _ in range(channels):
                        samples.append(value)
                sounds.append(pygame.mixer.Sound(buffer=samples.tobytes()))
            print("First-buzz sounds ready: C5, E5, G5, C6.", flush=True)
            return sounds
        except (pygame.error, ValueError) as exc:
            print(f"Audio unavailable; buzzer will run silently: {exc}", flush=True)
            return []

    def play_first_tone(self, player_number):
        if 1 <= player_number <= len(self.tone_sounds):
            try:
                self.tone_sounds[player_number - 1].play()
            except pygame.error as exc:
                print(f"Could not play first-buzz sound: {exc}", flush=True)

    def scan_controllers(self):
        """Rescan periodically, not just when the program launches."""
        self.last_scan_at = time.monotonic()
        try:
            count = pygame.joystick.get_count()
        except pygame.error as exc:
            print(f"Could not enumerate controllers: {exc}", flush=True)
            return
        active_ids = set()
        for index in range(count):
            try:
                joy = pygame.joystick.Joystick(index)
                joy.init()
                instance_id = joy.get_instance_id()
                active_ids.add(instance_id)
                if instance_id in self.by_id:
                    continue
                if len(self.players) >= 4:
                    # Keep the quiz limited to four players.
                    continue
                slot = Player(number=len(self.players) + 1)
                slot.joystick = joy
                slot.instance_id = instance_id
                slot.device_name = joy.get_name()
                slot.held_buttons = {
                    b for b in range(joy.get_numbuttons()) if joy.get_button(b)
                }
                slot.last_input = "No input yet"
                slot.input_count = 0
                self.by_id[instance_id] = slot
                self.players.append(slot)
                if self.order:
                    self.reset_round()
                    print("Roster changed: round reset; scores preserved.", flush=True)
                print(
                    f"CONNECTED Player {slot.number}: {slot.device_name} "
                    f"(ID={instance_id}, buttons={joy.get_numbuttons()}, "
                    f"axes={joy.get_numaxes()}, hats={joy.get_numhats()})",
                    flush=True,
                )
            except pygame.error as exc:
                print(f"Could not open gamepad #{index}: {exc}", flush=True)
        for instance_id in list(self.by_id):
            if instance_id not in active_ids:
                self.remove_controller(instance_id)

    def remove_controller(self, instance_id):
        player = self.by_id.pop(instance_id, None)
        if player is None:
            return
        print(f"DISCONNECTED Player {player.number}: {player.device_name}", flush=True)
        try:
            player.joystick.quit()
        except pygame.error:
            pass
        self.players.remove(player)
        # Keep displayed player numbers consecutive, and prevent an existing
        # buzz or scoring decision from being applied to the wrong player.
        for index, remaining in enumerate(self.players, 1):
            remaining.number = index
        self.reset_round()
        print("Player numbers updated after disconnect.", flush=True)

    def reset_round(self):
        self.order.clear()
        self.round_number += 1
        # Re-arm only after any currently held buttons have been released.
        for player in self.players:
            if player.connected:
                try:
                    player.held_buttons.update(
                        b for b in range(player.joystick.get_numbuttons())
                        if player.joystick.get_button(b)
                    )
                except pygame.error:
                    pass
        print(f"ROUND {self.round_number}: Ready", flush=True)

    def award_win(self, number):
        """Add one point to a connected player; repeatable at any time."""
        if self.test_mode:
            return
        player = next((p for p in self.players if p.number == number), None)
        if player is None:
            print(f"Score ignored: Player {number} is not participating.", flush=True)
            return
        if not player.connected:
            print(f"Score ignored: Player {number} has no connected controller.", flush=True)
            return
        player.points += 1
        print(f"POINT ADDED: Player {number} (total Points: {player.points}).", flush=True)

    def subtract_point(self, number):
        """Subtract one point from a connected player, including below zero."""
        if self.test_mode:
            return
        player = next((p for p in self.players if p.number == number), None)
        if player is None or not player.connected:
            print(f"Point removal ignored: Player {number} is not connected.", flush=True)
            return
        player.points -= 1
        print(f"POINT REMOVED: Player {number} (total Points: {player.points}).", flush=True)

    def set_test_mode(self, enabled):
        if enabled == self.test_mode:
            return
        self.test_mode = enabled
        if enabled:
            print("TEST MODE ON: Press buttons or move sticks; no scores recorded.", flush=True)
        else:
            print("TEST MODE OFF: Starting a fresh quiz round.", flush=True)
            self.reset_round()

    def report_test_input(self, player, description):
        player.last_input = description
        player.last_input_at = time.monotonic()
        player.input_count += 1
        print(f"TEST Player {player.number}: {description}", flush=True)

    def handle_button(self, event):
        player = self.by_id.get(event.instance_id)
        if player is None:
            # Device might have connected since the last scan. Do not lose the
            # first event if we can discover it right now.
            self.scan_controllers()
            player = self.by_id.get(event.instance_id)
            if player is None:
                return

        is_down = event.type == pygame.JOYBUTTONDOWN
        if not is_down:
            player.held_buttons.discard(event.button)
            if self.test_mode:
                self.report_test_input(player, f"Button {event.button} released")
            return

        # Ignore duplicate button-down events while the same button is held.
        if event.button in player.held_buttons:
            return
        player.held_buttons.add(event.button)

        if self.test_mode:
            self.report_test_input(player, f"Button {event.button} PRESSED")
            return

        if any(item[0] == player.number for item in self.order):
            return

        self.order.append((player.number, event.button, time.monotonic_ns()))
        if len(self.order) == 1:
            self.play_first_tone(player.number)
        rank = len(self.order)
        label = ("First", "Second", "Third", "Fourth")[rank - 1]
        print(f"{label.upper()}: Player {player.number} (button {event.button})",
              flush=True)

    def handle_analog(self, event):
        if not self.test_mode:
            return
        player = self.by_id.get(event.instance_id)
        if player is None:
            return
        if event.type == pygame.JOYAXISMOTION:
            # Avoid a flood of messages for tiny stick drift.
            if abs(event.value) >= 0.75:
                message = f"Axis {event.axis}: {event.value:+.2f}"
            else:
                return
        elif event.type == pygame.JOYHATMOTION:
            message = f"D-pad {event.hat}: {event.value}"
        else:
            return
        # Axes can repeat rapidly; only report changes to the visible message.
        if message != player.last_input:
            self.report_test_input(player, message)

    def text(self, text, x, y, font=None, color=TEXT):
        font = font or self.font
        self.screen.blit(font.render(str(text), True, color), (x, y))

    @staticmethod
    def truncate(text, length=46):
        return text if len(text) <= length else text[:length - 3] + "..."

    def draw(self):
        self.screen.fill(BG)
        connected = len(self.by_id)
        total = len(self.players)
        self.text("QUIZ GAMEPAD BUZZER", 35, 22, self.title_font)
        self.text(
            f"{connected} controller(s) connected (max 4)    |    Round {self.round_number}"
            f"    |    {'CONTROLLER TEST' if self.test_mode else 'QUIZ MODE'}",
            38, 78, self.small_font, MUTED
        )

        pygame.draw.rect(self.screen, PANEL, (32, 112, 936, 126), border_radius=14)
        if self.test_mode:
            self.text("CONTROLLER TEST MODE", 52, 135, self.banner_font, BLUE)
            self.text("Press buttons or move sticks. Input appears beside each player.",
                      52, 184, self.small_font, MUTED)
            self.text("Press T again to return to the quiz with a fresh round.",
                      52, 208, self.small_font, MUTED)
        elif connected == 0:
            self.text("Connect up to four gamepads", 52, 138,
                      self.banner_font, YELLOW)
            self.text("Players appear automatically as controllers connect.",
                      52, 190, self.small_font, MUTED)
        elif not self.order:
            self.text("Ready - Press any gamepad button", 52, 138,
                      self.banner_font, GREEN)
            self.text("Buzzes set the order; 1-4 adds Points, Shift+1-4 subtracts Points.",
                      52, 190, self.small_font, MUTED)
        else:
            self.text(f"First to buzz: PLAYER {self.order[0][0]}", 52, 138,
                      self.banner_font, GREEN)
            self.text("Use 1-4 to add Points, Shift+1-4 to subtract; SPACE resets buzzes.",
                      52, 190, self.small_font, MUTED)

        card_h, gap, top = 94, 11, 258
        if not self.players:
            self.text("No controllers connected", 53, top + 28, self.font, MUTED)
        for idx, player in enumerate(self.players):
            y = top + idx * (card_h + gap)
            pygame.draw.rect(self.screen, PANEL, (32, y, 936, card_h), border_radius=12)
            pygame.draw.rect(self.screen, COLORS[idx], (32, y, 8, card_h),
                             border_top_left_radius=8, border_bottom_left_radius=8)
            # Highlight only the first buzzer in the current round. Space clears
            # self.order, so the white outline disappears on the next round.
            if not self.test_mode and self.order and self.order[0][0] == player.number:
                pygame.draw.rect(self.screen, (255, 255, 255),
                                 (32, y, 936, card_h), width=3, border_radius=12)
            self.text(f"PLAYER {player.number}", 53, y + 10, self.font, COLORS[idx])
            self.text(self.truncate(player.device_name), 53, y + 47, self.small_font, MUTED)
            self.text("Connected" if player.connected else "Disconnected", 470, y + 12,
                      self.small_font, GREEN if player.connected else RED)
            self.text(f"Points: {player.points}", 470, y + 45, self.small_font, MUTED)

            if self.test_mode:
                label = "Testing" if player.connected else "No Device"
                color = BLUE if player.connected else YELLOW
            else:
                rank = next((i for i, row in enumerate(self.order, 1)
                             if row[0] == player.number), None)
                if rank is not None:
                    label = ("First", "Second", "Third", "Fourth")[rank - 1]
                    color = GREEN if rank == 1 else YELLOW
                elif player.connected:
                    label, color = "Ready", GREEN
                else:
                    label, color = "No Device", YELLOW
            self.text(label, 739, y + 10, self.font, color)
            if self.test_mode and player.connected:
                self.text(self.truncate(player.last_input, 26),
                          739, y + 49, self.small_font, MUTED)

        footer_y = 692
        self.text("1-4: +1    Shift+1-4: -1    SPACE: Next    T: Test    C: Clear    ESC: Quit",
                  37, footer_y, self.small_font, TEXT)
        pygame.display.flip()

    def run(self):
        print("Quiz buzzer started. 1-4=award Point; Shift+1-4=remove Point; "
              "T=test mode; Space=new round/skip; C=clear Points; Esc=quit.", flush=True)
        running = True
        while running:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        running = False
                    elif event.key == pygame.K_t:
                        self.set_test_mode(not self.test_mode)
                    elif event.key == pygame.K_SPACE and not self.test_mode:
                        self.reset_round()
                    elif not self.test_mode and event.key in (
                        pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4,
                        pygame.K_KP1, pygame.K_KP2, pygame.K_KP3, pygame.K_KP4,
                    ):
                        number_keys = {
                            pygame.K_1: 1, pygame.K_2: 2,
                            pygame.K_3: 3, pygame.K_4: 4,
                            pygame.K_KP1: 1, pygame.K_KP2: 2,
                            pygame.K_KP3: 3, pygame.K_KP4: 4,
                        }
                        number = number_keys[event.key]
                        if event.mod & pygame.KMOD_SHIFT:
                            self.subtract_point(number)
                        else:
                            self.award_win(number)
                    elif event.key == pygame.K_c:
                        for player in self.players:
                            player.points = 0
                        print("Scores cleared", flush=True)
                elif event.type == pygame.JOYDEVICEADDED:
                    self.scan_controllers()
                elif event.type == pygame.JOYDEVICEREMOVED:
                    self.remove_controller(event.instance_id)
                elif event.type in (pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP):
                    self.handle_button(event)
                elif event.type in (pygame.JOYAXISMOTION, pygame.JOYHATMOTION):
                    self.handle_analog(event)

            if time.monotonic() - self.last_scan_at >= 0.5:
                self.scan_controllers()
            self.draw()
            self.clock.tick(120)
        pygame.quit()


def main():
    BuzzerApp().run()


if __name__ == "__main__":
    main()
