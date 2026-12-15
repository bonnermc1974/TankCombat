"""Local keyboard -> InputFrame.

W/S drive forward and back, A/D turn the hull, Left/Right arrows turn the turret, Space fires.
Up/Down arrows do nothing (D39).
"""
import pygame

from game.sim.inputs import InputFrame


class KeyboardInput:
    def sample(self, tick):
        k = pygame.key.get_pressed()
        throttle = (1 if k[pygame.K_w] else 0) - (1 if k[pygame.K_s] else 0)
        turn = (1 if k[pygame.K_d] else 0) - (1 if k[pygame.K_a] else 0)
        traverse = (1 if k[pygame.K_RIGHT] else 0) - (1 if k[pygame.K_LEFT] else 0)
        return InputFrame(tick, throttle, turn, bool(k[pygame.K_SPACE]), traverse)
