"""Local keyboard -> InputFrame. Gamepad support comes in build step 6."""
import pygame

from game.sim.inputs import InputFrame


class KeyboardInput:
    def sample(self, tick):
        k = pygame.key.get_pressed()
        fwd = k[pygame.K_w] or k[pygame.K_UP]
        back = k[pygame.K_s] or k[pygame.K_DOWN]
        left = k[pygame.K_a] or k[pygame.K_LEFT]
        right = k[pygame.K_d] or k[pygame.K_RIGHT]
        throttle = (1 if fwd else 0) - (1 if back else 0)
        turn = (1 if right else 0) - (1 if left else 0)
        return InputFrame(tick, throttle, turn, bool(k[pygame.K_SPACE]))
