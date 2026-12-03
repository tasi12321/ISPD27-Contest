// 1-bit half adder（前後各一層 DFF），CTS 前的 gate-level netlist。
// DFFHQNx1 只有 QN（反相）輸出：
//   a_r.QN = ~a, b_r.QN = ~b
//   s_r.D = XNOR(~a,~b) = ~(a^b)  -> s_r.QN = a^b = sum
//   c_r.D = OR(~a,~b)   = ~(a&b)  -> c_r.QN = a&b = cout
module halfadder (clk, a, b, sum, cout);
  input clk;
  input a;
  input b;
  output sum;
  output cout;

  wire a_n, b_n, sum_n, cout_n;

  DFFHQNx1_ASAP7_75t_R a_r (.CLK(clk), .D(a), .QN(a_n));
  DFFHQNx1_ASAP7_75t_R b_r (.CLK(clk), .D(b), .QN(b_n));
  XNOR2x1_ASAP7_75t_R u_xnor (.A(a_n), .B(b_n), .Y(sum_n));
  OR2x2_ASAP7_75t_R u_or (.A(a_n), .B(b_n), .Y(cout_n));
  DFFHQNx1_ASAP7_75t_R s_r (.CLK(clk), .D(sum_n), .QN(sum));
  DFFHQNx1_ASAP7_75t_R c_r (.CLK(clk), .D(cout_n), .QN(cout));
endmodule
