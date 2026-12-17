"""Use a MotorLab motor_model.json in another program (numpy only).

    python examples/motor_model_example.py motor_model_AUTO-xxxx.json

The motor + drive is a closed-loop position servo: theta = G(s) e^(-tau s) theta_cmd,
in rad. For a controller (an inverted pendulum, say) use it as the actuator:
your controller outputs theta_cmd every Ts, the motor follows with this model,
within limits (max speed, max acceleration).
"""
import json
import sys

import numpy as np


class MotorModel:
    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            self.data = json.load(f)
        m = self.data["model"]
        if m is None:
            raise ValueError("このJSONには同定モデルがありません（11 同定が未実施か失敗）")
        d = m["discrete"]
        self.Ts = d["Ts"]
        self.A, self.B = np.array(d["A"], float), np.array(d["B"], float)
        self.C, self.D = np.array(d["C"], float), np.array(d["D"], float)
        self.delay = d["delay_samples"]
        self.limits = self.data["limits"]
        self.reset()

    def reset(self, theta=0.):
        n = len(self.A)
        # Start at rest at theta: x = steady state for a constant input theta / gain.
        gain = self.data["model"]["gain"]
        u0 = theta / gain if gain else 0.
        self.x = (np.linalg.solve(np.eye(n) - self.A, self.B * u0) if n else np.zeros((0, 1)))
        self.queue = [u0] * self.delay

    def step(self, theta_cmd):
        """Advance one Ts with this position command [rad]; returns theta [rad]."""
        self.queue.append(theta_cmd)
        u = self.queue.pop(0)
        y = (self.C @ self.x + self.D * u).item() if len(self.A) else (self.D * u).item()
        if len(self.A):
            self.x = self.A @ self.x + self.B * u
        return y


def main(path):
    motor = MotorModel(path)
    m = motor.data["model"]
    print("伝達関数:", m["transfer_function"]["text"])
    print("帯域 [Hz]:", motor.data["performance"]["bandwidth_hz"])
    print("最高速度 [rad/s]:", motor.limits["max_speed_rad_s"],
          "最大加速度 [rad/s^2]:", motor.limits["max_acceleration_rad_s2"])
    # Step of 0.1 rad: print the response for the first 50 ms.
    out = [motor.step(0.1) for _ in range(int(0.05 / motor.Ts))]
    for k in range(0, len(out), 5):
        print(f"t={k * motor.Ts * 1000:5.1f} ms  theta={out[k]:.5f} rad")
    return out


if __name__ == "__main__":
    main(sys.argv[1])
